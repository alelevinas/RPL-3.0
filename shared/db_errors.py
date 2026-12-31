import re

from fastapi import FastAPI, HTTPException, Request, status
from sqlalchemy.exc import DataError

MYSQL_DATA_TOO_LONG = 1406

# What people know the columns as. The web app shows these messages as they are.
COLUMN_NAMES = {
    "name": "El nombre",
    "surname": "El apellido",
    "description": "La descripción",
    "compilation_flags": "Las opciones de compilación",
    "test_in": "La entrada de la prueba",
    "test_out": "La salida esperada de la prueba",
}


def too_long_message(error: DataError) -> str | None:
    """The message for a value that doesn't fit in its column, or None if the error is another one."""
    code, *rest = getattr(error.orig, "args", None) or (None,)
    if code != MYSQL_DATA_TOO_LONG:
        return None
    column = re.search(r"column '(\w+)'", str(rest))
    if column and column[1] == "data":
        return "El contenido es demasiado grande: el máximo es 64 KB (los archivos, ya comprimidos)."
    subject = COLUMN_NAMES.get(column[1], "Uno de los datos") if column else "Uno de los datos"
    return f"{subject} supera el largo máximo."


def add_data_error_handler(app: FastAPI) -> None:
    """Say that a value is too long instead of failing with a 500."""

    @app.exception_handler(DataError)
    async def data_error_handler(request: Request, error: DataError):
        message = too_long_message(error)
        if message is None:
            raise error  # The handler for unexpected errors logs it and answers 500
        too_large = HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, message)
        return await app.exception_handlers[HTTPException](request, too_large)
