from a2wsgi import ASGIMiddleware
from app.main import app as fastapi_app

app = ASGIMiddleware(fastapi_app)
