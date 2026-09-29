import base64
from ..wordpress import wordpress_base
from ..wordpress import wordpress_compat
from ..wordpress import wordpress_media


def woocommerce_upload_image(woo_instance, image_binary_data, name, mimetype):
    """
    Upload an image to a WooCommerce store via WordPress XML-RPC.

    Args:
        woo_instance: WooCommerce connection object containing URL and credentials.
        image_binary_data: Base64-encoded image data.
        name: Base name for the uploaded file.
        mimetype: MIME type of the image (e.g., 'image/jpeg').

    Returns:
        dict: Metadata of the uploaded file (id, file, url, type), or an empty dict on failure.
    """
    if not image_binary_data or not name or not woo_instance.woocommerce_admin_username or not woo_instance.woocommerce_admin_password:
        return {}
    client = wordpress_base.BaseClient('%s/xmlrpc.php' % woo_instance.woocommerce_url, woo_instance.woocommerce_admin_username, woo_instance.woocommerce_admin_password)
    binary_data = base64.decodebytes(image_binary_data)
    data = {
        'name': '%s_%s.%s' % (name, woo_instance.id, mimetype.split("/")[1]),
        'type': mimetype,
        'bits': wordpress_compat.xmlrpc_client.Binary(binary_data)
    }

    record = client.call(wordpress_media.UploadImageFile(data))
    return record
