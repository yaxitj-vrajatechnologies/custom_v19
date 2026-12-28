"""Standalone mocked transport tests: python -m unittest discover -s tests."""
import unittest
from unittest.mock import Mock, patch
from graphql.client import Client, GraphQLError, gid, legacy_id, shop_host
from graphql import imports


def response(status=200, body=None, headers=None):
    """Create a minimal HTTP response mock."""
    result = Mock(status_code=status, headers=headers or {})
    result.json.return_value = body
    return result


class ClientTests(unittest.TestCase):
    """Test scoped transport and cursor behavior without live Shopify or Odoo."""

    def setUp(self):
        """Use a non-real test store and synthetic token."""
        self.client = Client('demo.myshopify.com', 'synthetic-token')

    def test_id_conversion(self):
        """Keep old numeric IDs and preserve opaque references."""
        self.assertEqual(gid('Product', '123'), 'gid://shopify/Product/123')
        self.assertEqual(legacy_id('gid://shopify/Product/123'), '123')
        self.assertEqual(legacy_id('gid://shopify/InventoryLevel/123?inventory_item_id=4'),
                         'gid://shopify/InventoryLevel/123?inventory_item_id=4')
        with self.assertRaises(GraphQLError):
            gid('Product', 'gid://shopify/Order/123')

    def test_host_validation(self):
        """Never send a token to arbitrary hosts or credential-bearing URLs."""
        self.assertEqual(shop_host('https://demo.myshopify.com/'), 'demo.myshopify.com')
        for url in ('http://demo.myshopify.com', 'https://example.org',
                    'https://demo.myshopify.com@example.org', 'https://demo.myshopify.com/path'):
            with self.assertRaises(GraphQLError):
                shop_host(url)

    @patch('graphql.client.requests.post')
    def test_scoped_request(self, post):
        """Use explicit store URL/token and GraphQL variables."""
        post.return_value = response(body={'data': {'shop': {'name': 'Demo'}}})
        self.assertEqual(self.client.execute('query { shop { name } }')['shop']['name'], 'Demo')
        self.assertIn('demo.myshopify.com/admin/api/2026-10/graphql.json', post.call_args.args[0])
        self.assertEqual(post.call_args.kwargs['headers']['X-Shopify-Access-Token'], 'synthetic-token')
        self.assertFalse(post.call_args.kwargs['allow_redirects'])

    @patch('graphql.client.requests.post')
    def test_partial_response(self, post):
        """Reject partial data and avoid leaking error payloads."""
        post.return_value = response(body={'data': {'shop': {}}, 'errors': [{'message': 'secret customer'}]})
        with self.assertRaises(GraphQLError) as error:
            self.client.execute('query { shop { name } }')
        self.assertNotIn('secret customer', str(error.exception))

    @patch('graphql.client.time.sleep')
    @patch('graphql.client.requests.post')
    def test_throttle(self, post, sleep):
        """Retry bounded throttling and recover."""
        post.side_effect = [response(429), response(body={'data': {'shop': {'name': 'ok'}}})]
        self.assertEqual(self.client.execute('query { shop { name } }')['shop']['name'], 'ok')
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once()

    @patch('graphql.client.requests.post')
    def test_mutation_errors(self, post):
        """Do not accept mutation userErrors."""
        post.return_value = response(body={'data': {'productUpdate': {'userErrors': [{'message': 'x'}]}}})
        with self.assertRaises(GraphQLError):
            self.client.execute('mutation { productUpdate { userErrors { message } } }', mutation=True)

    @patch('graphql.client.requests.post')
    def test_pagination(self, post):
        """Follow cursor and keep search variables across pages."""
        def page(ref, has_next, cursor):
            return response(body={'data': {'products': {'nodes': [{'id': ref}],
                                 'pageInfo': {'hasNextPage': has_next, 'endCursor': cursor}}}})
        post.side_effect = [page('1', True, 'a'), page('2', False, None)]
        self.assertEqual(list(imports.refs(self.client, 'products', 'status:active')), ['1', '2'])
        self.assertEqual(post.call_args.kwargs['json']['variables']['after'], 'a')
        self.assertEqual(post.call_args.kwargs['json']['variables']['query'], 'status:active')

    @patch('graphql.client.requests.post')
    def test_cursor_loop(self, post):
        """Stop on a repeated cursor instead of looping forever."""
        post.return_value = response(body={'data': {'products': {'nodes': [],
                            'pageInfo': {'hasNextPage': True, 'endCursor': 'same'}}}})
        with self.assertRaises(GraphQLError):
            list(imports.refs(self.client, 'products', ''))
