try:
    import xmlrpclib as xmlrpc_client
except ImportError:
    from xmlrpc import client as xmlrpc_client

try:
    import httplib as http_client
except ImportError:
    from http import client as http_client


import types
try:
    dict_type = types.DictType
except AttributeError:
    dict_type = dict


try:
    from ConfigParser import ConfigParser
except ImportError:
    from configparser import ConfigParser

try:
    unicode('test')
except NameError:
    def unicode(s):
        return s
