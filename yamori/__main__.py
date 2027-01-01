import os

import uvicorn

from .app import create_app

uvicorn.run(create_app(), host=os.getenv("YAMORI_HOST", "127.0.0.1"),
            port=int(os.getenv("YAMORI_PORT", "8000")))
