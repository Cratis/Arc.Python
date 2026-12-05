// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import { Guid } from '@cratis/fundamentals';
import { BooksForAuthor } from './BooksForAuthor';
import { AddBookForm } from '../registration/AddBookForm';
import { LoanButton } from '../borrowing/LoanButton';

/** The live shelf of one author. Borrowing shows only for callers who hold the Plus audience. */
export function AuthorBooks({ authorId }: { authorId: Guid }) {
    const [books] = BooksForAuthor.use({ authorId });
    return <>
        <ul className="books">
            {books.data.map(book => <li key={String(book.id)}>
                <span>{book.title}</span>
                {book.onLoan && <span className="on-loan">on loan</span>}
                <LoanButton bookId={book.id} onLoan={book.onLoan} />
            </li>)}
        </ul>
        <AddBookForm authorId={authorId} />
    </>;
}
