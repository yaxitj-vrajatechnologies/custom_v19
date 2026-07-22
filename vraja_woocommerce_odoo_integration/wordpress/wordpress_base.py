import collections
import sys
from .. import *
from . wordpress_exceptions import XmlRpcServerConnectionError, XmlRpcUnsupportedMethodError, XmlRpcInvalidCredentialsError, XmlRpcDisabledError
from . wordpress_compat import xmlrpc_client, dict_type


class BaseClient(object):
    """
    Client for communicating with a WordPress XML-RPC endpoint.
    """
  

    def __init__(self, url, username, password, blog_id=0, transport=None):
        self.url = url
        self.username = username
        self.password = password
        self.blog_id = blog_id

        try:
            self.server = xmlrpc_client.ServerProxy(url)
            self.supported_methods = self.server.mt.supportedMethods()
        except xmlrpc_client.ProtocolError:
            e = sys.exc_info()[1]
            raise XmlRpcServerConnectionError(repr(e))

    def call(self, method):
        if method.xml_method_name not in self.supported_methods:
            raise XmlRpcUnsupportedMethodError(method.xml_method_name)

        server_method = getattr(self.server, method.xml_method_name)
        args = method.get_args(self)

        try:
            raw_result = server_method(*args)
        except xmlrpc_client.Fault:
            e = sys.exc_info()[1]
            if e.faultCode == 403:
                raise XmlRpcInvalidCredentialsError(e.faultString)
            elif e.faultCode == 405:
                raise XmlRpcDisabledError(e.faultString)
            else:
                raise
        return method.process_result(raw_result)


class XmlRpcMethod(object):
    """
    Base class for XML-RPC methods.

    Child classes can override methods and properties to customize behavior:

    Properties:
        * `xml_method_name`: XML-RPC method name (e.g., 'wp.uploadFile')
        * `xml_method_args`: Tuple of method-specific required parameters
        * `xml_optional_args`: Tuple of method-specific optional parameters
        * `results_class`: Python class which will convert an XML-RPC response dict into an object
    """
    xml_method_name = None
    xml_method_args = tuple()
    xml_optional_args = tuple()
    results_class = None

    def __init__(self, *args, **kwargs):
        if self.xml_method_args or self.xml_optional_args:
            if self.xml_optional_args:
                max_num_args = len(self.xml_method_args) + len(self.xml_optional_args)
                if not (len(self.xml_method_args) <= len(args) <= max_num_args):
                    raise ValueError("Invalid number of parameters to %s" % self.xml_method_name)
            else:
                if len(args) != len(self.xml_method_args):
                    raise ValueError("Invalid number of parameters to %s" % self.xml_method_name)

            for i, arg_name in enumerate(self.xml_method_args):
                setattr(self, arg_name, args[i])

            if self.xml_optional_args:
                for i, arg_name in enumerate(self.xml_optional_args, start=len(self.xml_method_args)):
                    if i >= len(args):
                        break
                    setattr(self, arg_name, args[i])

        if 'results_class' in kwargs:
            self.results_class = kwargs['results_class']

    def default_args(self, client):
        """
        Return method-independent XML-RPC arguments.
        """
        return tuple()

    def get_args(self, client):
        """
        Build the final ordered argument list for the XML-RPC call.
        """
        default_args = self.default_args(client)

        if self.xml_method_args or self.xml_optional_args:
            optional_args = getattr(self, 'xml_optional_args', tuple())
            args = []
            for arg in (self.xml_method_args + optional_args):
                if hasattr(self, arg):
                    obj = getattr(self, arg)
                    if hasattr(obj, 'struct'):
                        args.append(obj.struct)
                    else:
                        args.append(obj)
            args = list(default_args) + args
        else:
            args = default_args

        return args

    def process_result(self, raw_result):
        """
        Convert the XML-RPC response into Python objects if needed.
        """
        if self.results_class and raw_result:
            if isinstance(raw_result, dict_type):
                return self.results_class(raw_result)
            elif isinstance(raw_result, collections.Iterable):
                return [self.results_class(result) for result in raw_result]

        return raw_result


class AnonymousMethod(XmlRpcMethod):
    """
    XML-RPC method that does not require authentication.
    """
    pass


class AuthenticatedMethod(XmlRpcMethod):
    """
    XML-RPC method that includes blog ID and user credentials.
    """

    def default_args(self, client):
        return (client.blog_id, client.username, client.password)
