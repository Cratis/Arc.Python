```python
from cratis_arc import Arc, ForwardedIdentityHandler

arc = Arc("Library", packages=["library"])

# Arc for Python has no separate authentication middleware to switch on: every request goes through
# the application's authentication handlers. Add the development one only in development.
if arc.options.is_development:
    arc.add_authentication_handler(ForwardedIdentityHandler())
```
