from fastapi import Request
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.exceptions import CustomAppError


async def request_validation_handler(_: Request, exc: RequestValidationError):
    formatted_errors = []
    for err in exc.errors():
        print(err, flush=True)
        field = err["loc"][-1]

        formatted_errors.append({"field": field, "message": err["msg"]})

    return JSONResponse(
        status_code=422,
        content={
            "error": "RequestValidationError",
            "message": "Alguns dados enviados estão inválidos",
            "details": formatted_errors,
        },
    )


async def response_validation_handler(_: Request, exc: ResponseValidationError):
    print(exc.errors(), flush=True)
    return JSONResponse(
        status_code=500,
        content={
            "error": "ReponseValidationError",
            "message": "Houve um erro de validação nos dados retornados pela API",
        },
    )


async def integrity_error_handler(_: Request, exc: IntegrityError):
    # depois troca pra logger
    print(exc, flush=True)
    print("-" * 20)
    print(exc.orig, flush=True)
    code = exc.orig.sqlstate

    match code:
        case "23505":
            message = "Esse registro já existe"

        case "23503":
            message = "Um dos itens informados não existe"

        case "23502":
            message = "Campo obrigatório não informado"

        case "23514":
            message = "Um dos valores informados é inválido"

        case _:
            message = "Não foi possível salvar os dados"

    return JSONResponse(
        status_code=400, content={"error": "IntegrityError", "detail": message}
    )


async def custom_error_handler(_: Request, exc: CustomAppError):
    status_code = exc.error_type.value

    return JSONResponse(
        status_code=status_code,
        content={"error": exc.error_type.name, "detail": exc.message},
    )
