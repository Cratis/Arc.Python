```python
import os

from cratis_arc import Arc
from cratis_arc_mongodb import MongoDB

from library.authors import Author

arc = Arc("Library", packages=["library"])
mongodb = MongoDB(url=os.environ.get("MONGODB_URL", "mongodb://localhost:27017"), database="library")
arc.use(mongodb)


async def create_author_indexes() -> None:
    authors = mongodb.collection(Author)
    await authors.create_index("name", unique=True, name="unique_author_name")


arc.on_startup(create_author_indexes)
```
