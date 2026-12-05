```python
import os

from cratis_arc import Arc
from cratis_arc_chronicle import Chronicle
from cratis_arc_mongodb import MongoDB

arc = Arc("Library", packages=["library"])
# Read models in MongoDB with camelCase member names; the Chronicle client always writes camelCase.
arc.use(
    MongoDB(
        url=os.environ.get("MONGODB_URL", "mongodb://localhost:27017/?replicaSet=rs0"),
        database="Library",
        naming_policy="camel_case",
    )
)
arc.use(Chronicle(os.environ.get("CHRONICLE_URL", "chronicle://localhost:35000"), event_store="Library"))

# Commands, queries, observable queries (WebSockets and SSE) and the /.cratis endpoints. Arc for Python
# serves no OpenAPI document and no static files: let Vite, or your web server, serve the React app.
app = arc.asgi()  # run it with: uvicorn library.main:app
```
