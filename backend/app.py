"""Local manufacturing MVP. Quantities use integer thousandths; money uses cents."""
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import os
import secrets
import sqlite3
from datetime import date, datetime, timezone, timedelta
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = os.environ.get('TABIQUE_DB', str(ROOT / 'data' / 'tabique.sqlite3'))
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(
 id INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('material','product')), unit TEXT NOT NULL,
 stock INTEGER NOT NULL DEFAULT 0 CHECK(stock>=0), minimum INTEGER NOT NULL DEFAULT 0 CHECK(minimum>=0),
 unit_cost INTEGER NOT NULL DEFAULT 0 CHECK(unit_cost>=0), created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bom(
 product_id INTEGER NOT NULL REFERENCES items(id), material_id INTEGER NOT NULL REFERENCES items(id),
 qty INTEGER NOT NULL CHECK(qty>0), PRIMARY KEY(product_id, material_id)
);
CREATE TABLE IF NOT EXISTS batches(
 id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES items(id), planned INTEGER NOT NULL CHECK(planned>0),
 completed INTEGER NOT NULL DEFAULT 0 CHECK(completed>=0), rejected INTEGER NOT NULL DEFAULT 0 CHECK(rejected>=0),
 status TEXT NOT NULL CHECK(status IN ('planned','running','completed','cancelled')), due TEXT, note TEXT NOT NULL DEFAULT '',
 created TEXT NOT NULL, closed TEXT, material_cost INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS batch_materials(
 batch_id INTEGER NOT NULL REFERENCES batches(id), material_id INTEGER NOT NULL REFERENCES items(id),
 required INTEGER NOT NULL CHECK(required>0), used INTEGER NOT NULL DEFAULT 0 CHECK(used>=0),
 cost INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(batch_id, material_id)
);
CREATE TABLE IF NOT EXISTS movements(
 id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id), qty INTEGER NOT NULL CHECK(qty<>0),
 reason TEXT NOT NULL, note TEXT NOT NULL, batch_id INTEGER REFERENCES batches(id), created TEXT NOT NULL,
 balance INTEGER NOT NULL CHECK(balance>=0)
);
CREATE INDEX IF NOT EXISTS movement_item_idx ON movements(item_id,id);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def scaled(value, factor=1000):
    return int((Decimal(str(value)) * factor).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def amount(value):
    return value / 1000


def money(value):
    return value / 100


@contextmanager
def db(write=False):
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA busy_timeout=10000')
    try:
        if write:
            conn.execute('BEGIN IMMEDIATE')
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.executescript(SCHEMA)


def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args)]


def get(conn, table, key):
    row = conn.execute(f'SELECT * FROM {table} WHERE id=?', (key,)).fetchone()
    if row is None:
        raise HTTPException(404, 'Registro no encontrado.')
    return row


def item_view(r):
    return {**dict(r), 'stock': amount(r['stock']), 'minimum': amount(r['minimum']), 'unit_cost': money(r['unit_cost'])}


def batch_view(r):
    return {**dict(r), 'material_cost': money(r['material_cost'])}


def movement(conn, item_id, qty, reason, note='', batch_id=None):
    item = get(conn, 'items', item_id)
    balance = item['stock'] + qty
    if balance < 0:
        raise HTTPException(409, f"Inventario insuficiente: {item['name']}.")
    if qty:
        conn.execute('UPDATE items SET stock=? WHERE id=?', (balance, item_id))
        conn.execute('INSERT INTO movements(item_id,qty,reason,note,batch_id,created,balance) VALUES(?,?,?,?,?,?,?)',
                     (item_id, qty, reason, note, batch_id, now(), balance))


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Qty = Annotated[Decimal, Field(gt=0, le=1_000_000, decimal_places=3)]
NonNegativeQty = Annotated[Decimal, Field(ge=0, le=1_000_000, decimal_places=3)]
Cost = Annotated[Decimal, Field(ge=0, le=1_000_000, decimal_places=2)]


class ItemIn(BaseModel):
    sku: Text
    name: Text
    kind: Literal['material', 'product']
    unit: Literal['pieza','m','m²','kg','g','litro','rollo','otro'] = 'pieza'
    minimum: NonNegativeQty = Decimal('0')
    unit_cost: Cost = Decimal('0')


class ItemEdit(BaseModel):
    name: Text
    minimum: NonNegativeQty
    unit_cost: Cost


class StockIn(BaseModel):
    item_id: int
    direction: Literal['in','out']
    quantity: Qty
    note: Text


class BomLine(BaseModel):
    material_id: int
    quantity: Qty


class BomIn(BaseModel):
    lines: list[BomLine] = Field(max_length=100)


class BatchIn(BaseModel):
    product_id: int
    planned: int = Field(gt=0, le=100000)
    due: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    note: str = Field(default='', max_length=500)


class ActualLine(BaseModel):
    material_id: int
    quantity: NonNegativeQty


class CompleteIn(BaseModel):
    completed: int = Field(ge=0, le=100000)
    rejected: int = Field(ge=0, le=100000)
    used: list[ActualLine] | None = Field(default=None, max_length=100)


security = HTTPBasic(auto_error=False)


def authorize(credentials: HTTPBasicCredentials | None = Depends(security)):
    user = os.environ.get('TABIQUE_USER', 'admin')
    password = os.environ.get('TABIQUE_PASSWORD')
    if not password:
        raise HTTPException(503, 'Configura TABIQUE_PASSWORD antes de utilizar el sistema.')
    ok_user = credentials is not None and secrets.compare_digest(credentials.username.encode(), user.encode())
    ok_pass = credentials is not None and secrets.compare_digest(credentials.password.encode(), password.encode())
    if not (ok_user and ok_pass):
        raise HTTPException(401, 'Usuario o contraseña incorrectos.', headers={'WWW-Authenticate': 'Basic realm="TabiqueERP"'})


from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app):
    init_db()
    yield


app = FastAPI(title='TabiqueERP', version='0.1.0', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
from fastapi import APIRouter
api = APIRouter(prefix='/api', dependencies=[Depends(authorize)])


@api.get('/items')
def list_items():
    with db() as conn:
        return [item_view(r) for r in rows(conn, 'SELECT * FROM items ORDER BY kind,name')]


@api.post('/items', status_code=201)
def create_item(body: ItemIn):
    if body.kind == 'product' and (body.unit != 'pieza' or body.minimum != body.minimum.to_integral_value()):
        raise HTTPException(422, 'Los productos terminados deben medirse en piezas enteras.')
    try:
        with db(True) as conn:
            cursor = conn.execute('INSERT INTO items(sku,name,kind,unit,minimum,unit_cost,created) VALUES(?,?,?,?,?,?,?)',
                                  (body.sku, body.name, body.kind, body.unit, scaled(body.minimum), scaled(body.unit_cost, 100), now()))
            return item_view(get(conn, 'items', cursor.lastrowid))
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, 'El código SKU ya existe.') from exc


@api.put('/items/{item_id}')
def edit_item(item_id: int, body: ItemEdit):
    with db(True) as conn:
        item = get(conn, 'items', item_id)
        if item['kind'] == 'product' and body.minimum != body.minimum.to_integral_value():
            raise HTTPException(422, 'El mínimo de productos debe ser en piezas enteras.')
        conn.execute('UPDATE items SET name=?,minimum=?,unit_cost=? WHERE id=?', (body.name, scaled(body.minimum), scaled(body.unit_cost, 100), item_id))
        return item_view(get(conn, 'items', item_id))


@api.post('/movements', status_code=201)
def create_movement(body: StockIn):
    with db(True) as conn:
        item = get(conn, 'items', body.item_id)
        if item['kind'] == 'product' and body.quantity != body.quantity.to_integral_value():
            raise HTTPException(422, 'Los productos terminados deben registrarse en piezas enteras.')
        qty = scaled(body.quantity) * (1 if body.direction == 'in' else -1)
        movement(conn, body.item_id, qty, 'manual_in' if qty > 0 else 'manual_out', body.note)
        return item_view(get(conn, 'items', body.item_id))


@api.get('/movements')
def list_movements():
    with db() as conn:
        return [{**r, 'qty': amount(r['qty']), 'balance': amount(r['balance'])} for r in rows(conn,
            'SELECT m.*,i.name,i.sku,i.unit FROM movements m JOIN items i ON i.id=m.item_id ORDER BY m.id DESC LIMIT 500')]


@api.get('/products/{product_id}/bom')
def get_bom(product_id: int):
    with db() as conn:
        if get(conn, 'items', product_id)['kind'] != 'product':
            raise HTTPException(422, 'Selecciona un producto terminado.')
        result = rows(conn, 'SELECT b.*,i.name,i.sku,i.unit,i.unit_cost FROM bom b JOIN items i ON i.id=b.material_id WHERE b.product_id=? ORDER BY i.name', (product_id,))
        return [{'material_id': r['material_id'], 'name': r['name'], 'sku': r['sku'], 'unit': r['unit'],
                 'quantity': amount(r['qty']), 'unit_cost': money(r['unit_cost'])} for r in result]


@api.put('/products/{product_id}/bom')
def set_bom(product_id: int, body: BomIn):
    with db(True) as conn:
        if get(conn, 'items', product_id)['kind'] != 'product':
            raise HTTPException(422, 'Selecciona un producto terminado.')
        if len({line.material_id for line in body.lines}) != len(body.lines):
            raise HTTPException(422, 'No repitas materiales en la receta.')
        for line in body.lines:
            if get(conn, 'items', line.material_id)['kind'] != 'material':
                raise HTTPException(422, 'La receta solo admite materias primas.')
        conn.execute('DELETE FROM bom WHERE product_id=?', (product_id,))
        conn.executemany('INSERT INTO bom VALUES(?,?,?)', [(product_id, line.material_id, scaled(line.quantity)) for line in body.lines])
    return get_bom(product_id)


@api.get('/batches')
def list_batches():
    with db() as conn:
        return [batch_view(r) for r in rows(conn, 'SELECT b.*,i.name,i.sku FROM batches b JOIN items i ON i.id=b.product_id ORDER BY b.id DESC')]


@api.post('/batches', status_code=201)
def create_batch(body: BatchIn):
    if body.due:
        try:
            date.fromisoformat(body.due)
        except ValueError:
            raise HTTPException(422, 'Fecha de entrega inválida.')
    with db(True) as conn:
        if get(conn, 'items', body.product_id)['kind'] != 'product':
            raise HTTPException(422, 'Selecciona un producto terminado.')
        lines = rows(conn, 'SELECT * FROM bom WHERE product_id=?', (body.product_id,))
        if not lines:
            raise HTTPException(422, 'Registra primero la receta del producto.')
        result = conn.execute('INSERT INTO batches(product_id,planned,status,due,note,created) VALUES(?,?,?,?,?,?)',
                              (body.product_id, body.planned, 'planned', body.due, body.note, now()))
        bid = result.lastrowid
        conn.executemany('INSERT INTO batch_materials(batch_id,material_id,required) VALUES(?,?,?)',
                         [(bid, r['material_id'], r['qty'] * body.planned) for r in lines])
        return batch_view(get(conn, 'batches', bid))


@api.get('/batches/{batch_id}/materials')
def batch_materials(batch_id: int):
    with db() as conn:
        get(conn, 'batches', batch_id)
        return [{**r, 'required': amount(r['required']), 'used': amount(r['used']), 'stock': amount(r['stock']), 'cost': money(r['cost'])} for r in rows(conn,
            'SELECT bm.*,i.name,i.unit,i.stock FROM batch_materials bm JOIN items i ON i.id=bm.material_id WHERE bm.batch_id=? ORDER BY i.name', (batch_id,))]


@api.post('/batches/{batch_id}/start')
def start_batch(batch_id: int):
    with db(True) as conn:
        batch = get(conn, 'batches', batch_id)
        if batch['status'] != 'planned':
            raise HTTPException(409, 'Solo puedes iniciar una orden planeada.')
        shortage = conn.execute('SELECT i.name FROM batch_materials b JOIN items i ON i.id=b.material_id WHERE b.batch_id=? AND b.required>i.stock LIMIT 1', (batch_id,)).fetchone()
        if shortage:
            raise HTTPException(409, f"Falta material: {shortage['name']}.")
        conn.execute("UPDATE batches SET status='running' WHERE id=?", (batch_id,))
        return batch_view(get(conn, 'batches', batch_id))


@api.post('/batches/{batch_id}/cancel')
def cancel_batch(batch_id: int):
    with db(True) as conn:
        batch = get(conn, 'batches', batch_id)
        if batch['status'] != 'planned':
            raise HTTPException(409, 'Solo puedes cancelar una orden planeada.')
        conn.execute("UPDATE batches SET status='cancelled',closed=? WHERE id=?", (now(), batch_id))
        return batch_view(get(conn, 'batches', batch_id))


@api.post('/batches/{batch_id}/complete')
def complete_batch(batch_id: int, body: CompleteIn):
    with db(True) as conn:
        batch = get(conn, 'batches', batch_id)
        if batch['status'] != 'running':
            raise HTTPException(409, 'La orden debe estar en producción.')
        total = body.completed + body.rejected
        if not 0 < total <= batch['planned']:
            raise HTTPException(422, 'La suma de piezas buenas y rechazadas debe ser positiva y no exceder lo planeado.')
        lines = rows(conn, 'SELECT * FROM batch_materials WHERE batch_id=?', (batch_id,))
        actual = {r.material_id: scaled(r.quantity) for r in body.used} if body.used is not None else None
        if actual is not None and (len(actual) != len(body.used) or set(actual) != {r['material_id'] for r in lines}):
            raise HTTPException(422, 'Registra el consumo real de cada material una sola vez.')
        cost = 0
        for r in lines:
            material = get(conn, 'items', r['material_id'])
            used = actual[r['material_id']] if actual is not None else r['required'] // batch['planned'] * total
            line_cost = (used * material['unit_cost'] + 500) // 1000
            movement(conn, material['id'], -used, 'production_use', f'Orden #{batch_id}', batch_id)
            conn.execute('UPDATE batch_materials SET used=?,cost=? WHERE batch_id=? AND material_id=?', (used, line_cost, batch_id, material['id']))
            cost += line_cost
        movement(conn, batch['product_id'], body.completed * 1000, 'production_output', f'Orden #{batch_id}', batch_id)
        conn.execute("UPDATE batches SET status='completed',completed=?,rejected=?,material_cost=?,closed=? WHERE id=?", (body.completed, body.rejected, cost, now(), batch_id))
        return batch_view(get(conn, 'batches', batch_id))


@api.get('/dashboard')
def dashboard():
    with db() as conn:
        low = [item_view(r) for r in rows(conn, "SELECT * FROM items WHERE kind='material' AND minimum>stock ORDER BY name")]
        active = conn.execute("SELECT count(*) FROM batches WHERE status IN ('planned','running')").fetchone()[0]
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec='seconds')
        finished = conn.execute("SELECT coalesce(sum(completed),0) FROM batches WHERE status='completed' AND closed>=?", (cutoff,)).fetchone()[0]
        return {'low_stock': low, 'active_batches': active, 'finished_last_7_days': finished,
                'products': conn.execute("SELECT count(*) FROM items WHERE kind='product'").fetchone()[0],
                'materials': conn.execute("SELECT count(*) FROM items WHERE kind='material'").fetchone()[0]}


app.include_router(api)
web = ROOT / 'web' / 'dist'
if web.is_dir():
    app.mount('/', StaticFiles(directory=web, html=True), name='web')
