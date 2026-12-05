# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

"""MongoDB for Cratis Arc for Python: tenant-aware read model collections and observable queries over change
streams.

>>> from cratis_arc import Arc
>>> from cratis_arc_mongodb import MongoDB
>>> arc = Arc("Library", packages=["library"]).use(MongoDB(url="mongodb://localhost:27017", database="library"))
"""

from importlib.metadata import PackageNotFoundError, version

from .codec import document
from .collection import Collection, Database, MongoQuery
from .connections import (
    ConnectionRequest,
    ConnectionResolution,
    ConnectionResolutionError,
    ConnectionResolver,
    HttpResolver,
    Identity,
    ResolvedConnection,
    TemplateResolver,
)
from .extension import DatabaseNameResolver, MongoDB, ServerResolver, default_database_name
from .naming import (
    AsDeclaredNamingPolicy,
    CamelCaseNamingPolicy,
    NamingPolicy,
    SnakeCaseNamingPolicy,
)
from .observation import ChangeStreamObservable, ChangeStreamsNotSupported

try:
    __version__ = version("cratis-arc-mongodb")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"

__all__ = [
    "AsDeclaredNamingPolicy",
    "CamelCaseNamingPolicy",
    "ChangeStreamObservable",
    "ChangeStreamsNotSupported",
    "Collection",
    "ConnectionRequest",
    "ConnectionResolution",
    "ConnectionResolutionError",
    "ConnectionResolver",
    "Database",
    "DatabaseNameResolver",
    "HttpResolver",
    "Identity",
    "MongoDB",
    "MongoQuery",
    "NamingPolicy",
    "ResolvedConnection",
    "ServerResolver",
    "SnakeCaseNamingPolicy",
    "TemplateResolver",
    "__version__",
    "default_database_name",
    "document",
]
