```python
import os

from cratis_arc import Arc
from cratis_arc_chronicle import Chronicle
from cratis_arc_mongodb import MongoDB

arc = Arc("Library", packages=["library"])
# camelCase is the default naming policy; the Chronicle client always writes camelCase.
arc.use(
    MongoDB(
        url=os.environ.get("MONGODB_URL", "mongodb://localhost:27017"), database="library", naming_policy="camel_case"
    )
)
arc.use(Chronicle(os.environ.get("CHRONICLE_URL", "chronicle://localhost:35000"), event_store="library"))

app = arc.asgi()
```
