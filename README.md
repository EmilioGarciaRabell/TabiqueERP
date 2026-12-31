# Tabique ERP

Sistema de gestión y producción para un taller de artículos de piel. Aplicación local en español, orientada a la captura por lotes y al trabajo de un administrador de planta.

## Versión inicial (0.1)

- Resumen de producción, órdenes activas y alertas de inventario.
- Catálogo de materias primas y productos con SKU, unidad, stock mínimo y costo de referencia.
- Entradas y salidas de inventario con historial y validación de existencias.
- Receta de materiales (BOM) por producto.
- Órdenes de producción con cantidades, fechas, notas y materiales requeridos.
- Cierre de lote con consumo real, piezas buenas y rechazadas; actualizaciones de inventario atómicas.
- Costo de materiales por lote, calculado con el costo de referencia del material al cierre.
- Inicio de sesión de administrador, persistencia local y herramienta de respaldo.

## Arranque local (Docker Compose)

1. Copia `.env.example` a `.env` (PowerShell: `Copy-Item .env.example .env`; Linux/macOS: `cp .env.example .env`).
2. Configura `TABIQUE_PASSWORD` con una contraseña larga, única (ASCII). No subas el archivo a GitHub.
3. Ejecuta `docker compose up --build -d`.
4. Abre **http://localhost:8000** e inicia sesión.

El puerto se publica exclusivamente en localhost; no exponemos el sistema a Internet. Para acceso remoto se debe usar un túnel privado y cifrado o acceso remoto al propio equipo. No usar HTTP sin cifrar a través de una red pública.

La base de datos persiste en `data/tabique.sqlite3`. No borres esa carpeta.

## Desarrollo sin Docker

Requisitos: Python 3.12 y Node.js 22+.

```bash
python -m venv .venv
# Activa el entorno virtual
pip install -r requirements.txt
cd web
npm ci
npm run build
cd ..
```

Configura la contraseña antes de arrancar:

```bash
# Linux/macOS
export TABIQUE_PASSWORD='tu-contraseña-local'
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

```powershell
# Windows PowerShell
$env:TABIQUE_PASSWORD = "tu-contraseña-local"
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

Para desarrollo del frontend, ejecuta `npm run dev` en `web/` mientras Uvicorn está activo. Vite redirige las peticiones API a localhost:8000.

## Flujo de trabajo inicial

1. Crea materiales (por ejemplo, piel en m², cierres por pieza).
2. Registra las entradas de materia prima.
3. Crea un producto y su receta de materiales por pieza.
4. Crea una orden de producción y verifica los materiales requeridos.
5. Inicia la orden. Al finalizar, registra piezas buenas, rechazos y consumo real; el inventario se actualizará en una sola transacción.
6. Consulta el historial de movimientos y el costo de materiales del lote.

La instalación comienza vacía; no se incluyen datos reales ni ficticios de la fábrica.

## Respaldo

```bash
docker compose exec app python -m backend.backup /app/backups
```

Sin Docker: `python -m backend.backup /ruta/a/respaldo`. El comando usa la API de respaldo de SQLite y verifica la integridad. Programa su ejecución diaria y copia los respaldos a otro dispositivo o almacenamiento protegido. **Todavía no se instala una tarea programada automáticamente.**

Para recuperar, detén la aplicación, conserva una copia de la base antigua y sus archivos WAL/SHM, y coloca el respaldo verificado como `data/tabique.sqlite3` sin archivos WAL/SHM antiguos. Prueba la recuperación con datos de prueba antes de usar datos reales.

## Pruebas

```bash
python -m unittest discover -s tests -v
cd web && npm run build
```

## Límites y siguientes pasos

La versión es un prototipo para validar el proceso real. SQLite permite empezar con un solo equipo y un escritor transaccional, sin instalar un servicio de base de datos adicional. Se evaluará PostgreSQL cuando se necesite mayor concurrencia o múltiples sedes.

No incluye aún reservas de material, avances parciales por etapa, compras con valoración histórica, costos de mano de obra, ventas, facturación, Shopify, gestión de empleados, roles múltiples ni automatizaciones de marketing. El stock se consume al cierre de la orden, no al iniciarla; no planificar órdenes simultáneas sin comprobar disponibilidad compartida. La moneda de referencia inicial es MXN. Ver [roadmap](docs/ROADMAP.md).

No almacenar credenciales, información de clientes, datos de empleados, diseños privados ni copias de la base de datos en el repositorio.
