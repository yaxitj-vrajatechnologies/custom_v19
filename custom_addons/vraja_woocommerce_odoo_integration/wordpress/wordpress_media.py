from . wordpress_base import *
from . wordpress import WordPressMedia


class GetMediaLibrary(AuthenticatedMethod):
    """
    Return a filtered list of media items as WordPressMedia objects.
    """
    xml_method_name = 'wp.getMediaLibrary'
    xml_method_args = ('filter',)
    results_class = WordPressMedia


class GetMediaItem(AuthenticatedMethod):
    """
    Return a single media item by attachment ID.
    """
    xml_method_name = 'wp.getMediaItem'
    xml_method_args = ('attachment_id',)
    results_class = WordPressMedia


class UploadImageFile(AuthenticatedMethod):
    """
    Upload a file to the wordpress media library.

    Returns: `dict` with keys `id`, `file` (filename), `url` (public URL), and `type` (MIME-type).
    """
    xml_method_name = 'wp.uploadFile'
    xml_method_args = ('data',)
