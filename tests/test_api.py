import os
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from backend import app as module


class ManufacturingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_path = module.DB_PATH
        module.DB_PATH = str(Path(self.temp.name) / 'test.sqlite3')
        self.old_password = os.environ.get('TABIQUE_PASSWORD')
        os.environ['TABIQUE_PASSWORD'] = 'test-only-password'
        self.client = TestClient(module.app)
        self.client.__enter__()
        self.client.auth = ('admin', 'test-only-password')

    def tearDown(self):
        self.client.__exit__(None, None, None)
        module.DB_PATH = self.old_path
        if self.old_password is None:
            os.environ.pop('TABIQUE_PASSWORD', None)
        else:
            os.environ['TABIQUE_PASSWORD'] = self.old_password
        self.temp.cleanup()

    def item(self, sku, kind='material', unit='m²', cost=100):
        r = self.client.post('/api/items', json={'sku':sku,'name':sku,'kind':kind,'unit':unit,'minimum':2,'unit_cost':cost})
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()['id']

    def stock(self, item, quantity, direction='in'):
        return self.client.post('/api/movements',json={'item_id':item,'quantity':quantity,'direction':direction,'note':'Prueba'})

    def setup_batch(self, stock=10):
        leather=self.item('PIEL')
        zipper=self.item('CIERRE', unit='pieza', cost=12)
        bag=self.item('BOLSA', 'product','pieza',0)
        self.stock(leather, stock)
        self.stock(zipper, 20)
        r=self.client.put(f'/api/products/{bag}/bom',json={'lines':[{'material_id':leather,'quantity':0.4},{'material_id':zipper,'quantity':1}]})
        self.assertEqual(r.status_code,200,r.text)
        r=self.client.post('/api/batches',json={'product_id':bag,'planned':10})
        self.assertEqual(r.status_code,201,r.text)
        return leather,zipper,bag,r.json()['id']

    def test_complete_with_waste_and_cost(self):
        leather,zipper,bag,batch=self.setup_batch()
        self.assertEqual(self.client.post(f'/api/batches/{batch}/start').status_code,200)
        # Changing a recipe after order creation must not change the order's requirements.
        self.client.put(f'/api/products/{bag}/bom',json={'lines':[{'material_id':leather,'quantity':0.8}]})
        payload={'completed':9,'rejected':1,'used':[{'material_id':leather,'quantity':4.5},{'material_id':zipper,'quantity':10}]}
        result=self.client.post(f'/api/batches/{batch}/complete',json=payload)
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()['material_cost'],570)
        stock={i['id']:i['stock'] for i in self.client.get('/api/items').json()}
        self.assertEqual(stock,{leather:5.5,zipper:10,bag:9})
        self.assertEqual(self.client.post(f'/api/batches/{batch}/complete',json=payload).status_code,409)
        self.assertEqual(self.client.get('/api/dashboard').json()['finished_last_7_days'],9)
        self.assertEqual(len(self.client.get('/api/movements').json()),5)

    def test_shortage_blocks_start(self):
        *_,batch=self.setup_batch(stock=1)
        self.assertEqual(self.client.post(f'/api/batches/{batch}/start').status_code,409)

    def test_atomic_completion_on_shortage(self):
        leather,zipper,bag,batch=self.setup_batch()
        self.client.post(f'/api/batches/{batch}/start')
        result=self.client.post(f'/api/batches/{batch}/complete',json={'completed':10,'rejected':0,'used':[{'material_id':leather,'quantity':4},{'material_id':zipper,'quantity':21}]})
        self.assertEqual(result.status_code,409)
        stock={i['id']:i['stock'] for i in self.client.get('/api/items').json()}
        self.assertEqual(stock,{leather:10,zipper:20,bag:0})
        self.assertEqual(self.client.get('/api/batches').json()[0]['status'],'running')
        self.assertEqual(len(self.client.get('/api/movements').json()),2)

    def test_negative_stock_and_duplicate_sku(self):
        item=self.item('PIEL')
        self.assertEqual(self.stock(item,1,'out').status_code,409)
        self.assertEqual(self.client.post('/api/items',json={'sku':'piel','name':'Duplicado','kind':'material'}).status_code,409)

    def test_edit_and_cancel(self):
        leather,_,_,batch=self.setup_batch()
        r=self.client.put(f'/api/items/{leather}',json={'name':'Piel café','minimum':1.5,'unit_cost':105})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()['stock'],10)
        self.assertEqual(self.client.post(f'/api/batches/{batch}/cancel').status_code,200)
        self.assertEqual(self.client.post(f'/api/batches/{batch}/start').status_code,409)

    def test_auth_required(self):
        self.client.auth=None
        self.assertEqual(self.client.get('/api/items').status_code,401)

    def test_material_precision(self):
        item=self.item('PIEL')
        self.stock(item,0.001)
        self.stock(item,0.002)
        self.assertEqual(self.client.get('/api/items').json()[0]['stock'],0.003)

if __name__=='__main__':
    unittest.main()
