"""Standalone regression tests for transport audit hooks and payload redaction."""
import json
import unittest
from unittest.mock import Mock, patch
import requests
from graphql.client import Client, GraphQLError
from graphql.diagnostics import formatted, operation_context
from graphql.imports import named_refs


def response(body,status=200):
    """Build an HTTP fixture with a request ID."""
    result=Mock(status_code=status,headers={'X-Request-ID':'test-request'})
    result.json.return_value=body
    return result


class DiagnosticTests(unittest.TestCase):
    """Capture actual callback events without a live store."""
    def setUp(self):
        """Use synthetic credentials and an in-memory audit sink."""
        self.events=[]
        self.client=Client('demo.myshopify.com','synthetic-secret',audit=self.events.append)

    @patch('graphql.client.requests.post')
    def test_success_metadata(self,post):
        """Successful reads retain source, timing, operation and correlation ID."""
        post.return_value=response({'data':{'product':{'id':'1','title':'Shirt'}}})
        with operation_context(operation='product_import',source_model='product.data.queue.line',source_id=12):
            self.client.execute('query Product{product{id title}}')
        e=self.events[0]
        self.assertEqual((e['status'],e['http_status'],e['source_id']),('success',200,12))
        self.assertEqual(e['correlation_id'],'test-request')
        self.assertEqual(e['graphql_operation'],'Product')
        self.assertIn('duration_ms',e)
        self.assertIn('request_at',e)

    @patch('graphql.client.requests.post')
    def test_user_errors(self,post):
        """HTTP 200 userErrors retain real paths/codes and do not trigger replay."""
        post.return_value=response({'data':{'inventorySetQuantities':{'userErrors':[{'field':['input','locationId'],'code':'INVALID','message':'Location not active'}]}}})
        with self.assertRaises(GraphQLError):self.client.execute('mutation Update{inventorySetQuantities{userErrors{message}}}',mutation=True)
        self.assertEqual(self.events[0]['status'],'user_errors')
        self.assertEqual(self.events[0]['response']['data']['inventorySetQuantities']['userErrors'][0]['code'],'INVALID')
        self.assertEqual(post.call_count,1)

    @patch('graphql.client.requests.post')
    def test_partial_errors(self,post):
        """Partial responses preserve GraphQL paths and failure classification."""
        post.return_value=response({'data':{'order':None},'errors':[{'message':'Access denied','path':['order'],'extensions':{'code':'ACCESS_DENIED'}}]})
        with self.assertRaises(GraphQLError):self.client.execute('query{order{id}}')
        self.assertEqual(self.events[0]['status'],'graphql_failure')
        self.assertEqual(self.events[0]['response']['errors'][0]['path'],['order'])

    @patch('graphql.client.requests.post')
    def test_timeout(self,post):
        """Never fabricate a response or replay an uncertain mutation."""
        post.side_effect=requests.Timeout('synthetic-secret')
        with self.assertRaises(GraphQLError) as exc:self.client.execute('mutation{create{id}}',mutation=True)
        self.assertEqual(exc.exception.retry_category,'uncertain')
        self.assertIsNone(self.events[0]['response'])
        self.assertEqual(post.call_count,1)
        self.assertNotIn('synthetic-secret',json.dumps(self.events))

    @patch('graphql.client.time.sleep')
    @patch('graphql.client.requests.post')
    def test_each_attempt(self,post,sleep):
        """Record every transient attempt separately."""
        post.side_effect=[response({},429),response({'data':{'shop':{'id':'1'}}})]
        self.client.execute('query{shop{id}}')
        self.assertEqual([e['attempt'] for e in self.events],[1,2])
        self.assertEqual([e['http_status'] for e in self.events],[429,200])

    @patch('graphql.client.requests.post')
    def test_redaction_preserves_request(self,post):
        """Keep diagnostic secrets out without modifying the actual API arguments."""
        variables={'email':'person@example.com','access_token':'synthetic-secret','input':{'quantity':25,'locationId':'2'}}
        post.return_value=response({'data':{'customer':{'firstName':'Private','email':'person@example.com'}}})
        self.client.execute('query{customers(query:"email:person@example.com"){id}}',variables)
        text=json.dumps(self.events)
        for secret in ('person@example.com','synthetic-secret','Private'):self.assertNotIn(secret,text)
        self.assertEqual(post.call_args.kwargs['json']['variables']['email'],'person@example.com')
        self.assertIn('quantity',text)

    def test_bounds_and_binary(self):
        """Omit binary data, signed URLs and credentials; bound retained text."""
        result=formatted({'binary':b'private','url':'https://upload.example/x?signature=secret','value':'secret','token':'secret','payload':['x'*10000]*200})
        self.assertNotIn('secret',result)
        self.assertLess(len(result),32800)
        self.assertIn('truncated',result)

    @patch('graphql.client.requests.post')
    def test_non_json(self,post):
        """Report HTTP failure even when the body is not JSON."""
        result=response(None,403);result.json.side_effect=ValueError('bad json');post.return_value=result
        with self.assertRaises(GraphQLError):self.client.execute('query{shop{id}}')
        self.assertEqual(self.events[0]['http_status'],403)
        self.assertIn('Non-JSON',self.events[0]['response']['notice'])

    @patch('graphql.client.requests.post')
    def test_order_label(self,post):
        """Discovery keeps #BOO1143 separate from the remote identifier."""
        post.return_value=response({'data':{'orders':{'nodes':[{'id':'gid://shopify/Order/1','name':'#BOO1143'}],'pageInfo':{'hasNextPage':False,'endCursor':None}}}})
        result=list(named_refs(self.client,'orders',''))
        self.assertEqual(result[0],{'id':'gid://shopify/Order/1','name':'#BOO1143'})
