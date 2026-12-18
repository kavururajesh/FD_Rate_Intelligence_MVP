"""The MVP web server: JSON API for the three screens (Overview, Analytics, AI Assistant) + the built React app.
Run: python -m src.main web     Live data is refreshed by the scheduled job (run_refresh_silent.bat), not from the screens."""

import mimetypes

from fastapi import APIRouter, FastAPI, HTTPException

from src.config import settings as S
from src.service import FDService

mimetypes.add_type("application/javascript", ".js")  # Windows registries sometimes map .js to text/plain, which blanks the page
mimetypes.add_type("text/css", ".css")
public = APIRouter()
svc = FDService()


@public.get("/health")
def health():
    return dict(status="ok", llm=svc.llm_label, source_mode=S.SOURCE_MODE, published_runs=len(svc.store.published_ids()))


def create_app() -> FastAPI:
    app = FastAPI(title="Corporate FD Rate Intelligence (MVP)", version="1.0")
    app.include_router(public)
    from src.api.web import router as web_router  # meta + AI assistant

    app.include_router(web_router)
    from src.api.market_api import router as market_router  # every Overview / Analytics chart + chart Q&A

    app.include_router(market_router)
    if S.LINK_CHECK:  # optional add-on: is every bank page reachable?
        from src.api.links_api import router as links_router

        app.include_router(links_router)
    dist = S.ROOT / "web" / "dist"  # built React app (no Node needed on the laptop)
    if (dist / "index.html").exists():
        from fastapi.responses import FileResponse
        from fastapi.staticfiles import StaticFiles

        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path == "api" or path.startswith("api/"):  # an unknown API address is a 404, not the web page
                raise HTTPException(404, "Not Found")
            f = (dist / path).resolve()
            return FileResponse(f if path and f.is_file() and dist in f.parents else dist / "index.html")

    return app
