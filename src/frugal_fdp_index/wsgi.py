import os

from .app import create_app
from .store import VirtuosoStore

store = VirtuosoStore(
    os.environ["FRUGAL_FDP_INDEX_VIRTUOSO_URL"],
    auth=(
        os.environ.get("FRUGAL_FDP_INDEX_VIRTUOSO_USER", "dba"),
        os.environ["FRUGAL_FDP_INDEX_VIRTUOSO_PASSWORD"],
    ),
)
app = create_app(store)

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5055)))
