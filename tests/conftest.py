import os
import sys
import tempfile
import types

# Variáveis mínimas para importar a app sem o .env (nenhum teste usa o banco)
os.environ.setdefault("SECRET_KEY", "test")
os.environ.setdefault("LOCAL_STORAGE", tempfile.mkdtemp(prefix="gad-test-"))
os.environ.setdefault(
    "DATABASE_DML_URL", "postgresql+asyncpg://test:test@localhost/test"
)

# python-magic precisa da libmagic do sistema; os testes não detectam MIME
try:
    import magic  # noqa: F401
except ImportError:
    stub = types.ModuleType("magic")
    stub.Magic = lambda *args, **kwargs: None
    sys.modules["magic"] = stub

# A app tem uma ordem de import própria (app.core -> schemas -> models): carrega
# ela inteira antes dos testes importarem módulos soltos
import app.app  # noqa: E402, F401
