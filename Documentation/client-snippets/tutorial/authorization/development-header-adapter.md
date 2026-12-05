```python
from cratis_arc import Arc, ArcOptions

options = ArcOptions()  # the environment comes from CRATIS_ENVIRONMENT
if options.is_development:
    # Authenticate from the x-ms-client-principal headers Lens and local proxies send. Only behind
    # ingress that strips them from clients; this is also the default in Development.
    options.trust_forwarded_identity_headers = True

arc = Arc("Library", packages=["library"], options=options)
```
