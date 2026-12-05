```python
from cratis_arc import Arc, ArcOptions

arc = Arc("Library", packages=["library"], options=ArcOptions(trust_forwarded_identity_headers=True))
```
