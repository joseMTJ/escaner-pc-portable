"""Pipeline de imágenes: foto de retrato, escaneo de documentos y CI."""

from . import ci, document, grid_removal, photo

__all__ = ["ci", "document", "grid_removal", "photo"]
