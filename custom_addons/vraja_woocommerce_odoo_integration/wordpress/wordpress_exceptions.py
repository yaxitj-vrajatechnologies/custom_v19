class XmlRpcServerConnectionError(Exception):
    """
    Error while attempting to connect to the XML-RPC endpoint.
    """
    pass


class XmlRpcUnsupportedMethodError(Exception):
    """
    Error while attempting to call a method that is not supported by the XML-RPC server.
    """
    pass


class XmlRpcDisabledError(Exception):
    """
    Error when XML-RPC services are disabled in WordPress server.
    """
    pass


class XmlRpcInvalidCredentialsError(Exception):
    """
    Error when the XML-RPC server rejects the user's credentials
    (username/password combination).
    """
    pass


class FieldConversionError(Exception):
    """
    Error while converting field Python value to XML-RPC value type.

    Attributes:
        `field`: name of the field
        `input_value`: value that was passed to the conversion function
    """

    def __init__(self, field, error):
        self.field = field
        self.error = error

    def __str__(self):
        return repr(self)

    def __repr__(self):
        return self.field
