# Copyright (c) Cratis. All rights reserved.
# Licensed under the MIT license. See LICENSE file in the project root for full license information.

from chronicle_library.books import (
    AddedBooks,
    BookAdded,
    BookBorrowed,
    BookLoans,
    BookLoansReducer,
    BookShelved,
    LoanNotifications,
    Shelf,
    ShelfFilled,
    ShelfProjection,
)
from cratis_arc import Arc
from cratis_arc.event_model.contributions import contributions_of
from cratis_arc_chronicle import Chronicle
from cratis_arc_chronicle.testing import FakeEventStores


def test_the_artifacts_of_the_application_are_contributed() -> None:
    arc = Arc("Library", packages=["chronicle_library"]).use(Chronicle(event_stores=FakeEventStores()))

    contribution = contributions_of(arc)

    ids = {c.type: c.id for c in contribution.event_types}
    assert ids[BookAdded] == "book-added" and ids[BookBorrowed] == "BookBorrowed"
    reactors = sorted(contribution.reactors, key=lambda r: r.id)
    assert [(r.type, r.handles, r.id) for r in reactors] == [
        (AddedBooks, (BookAdded,), "AddedBooks"),
        (LoanNotifications, (BookBorrowed,), "LoanNotifications"),
    ]
    by_type = {p.type: p for p in contribution.projections}
    reducer = by_type[BookLoansReducer]
    assert (reducer.kind, reducer.read_model) == ("reducer", BookLoans)
    assert set(reducer.consumes) == {BookAdded, BookBorrowed}
    shelf = by_type[ShelfProjection]
    assert (shelf.kind, shelf.read_model, shelf.consumes) == ("projection", Shelf, (BookShelved, ShelfFilled))
