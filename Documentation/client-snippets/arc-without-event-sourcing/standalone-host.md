```python
import os

from cratis_arc import Arc
from cratis_arc_mongodb import MongoDB

arc = Arc("Library", packages=["library"])
arc.use(MongoDB(url=os.environ.get("MONGODB_URL", "mongodb://localhost:27017"), database="library"))

app = arc.asgi()  # run it with: uvicorn library.main:app
```
