// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import { useState } from 'react';
import { RequireAvailable } from '@cratis/arc.react/availability';
import { useIdentity } from '@cratis/arc.react/identity';
import { Guid } from '@cratis/fundamentals';
import { BorrowBook } from './BorrowBook';
import { ReturnBook } from './ReturnBook';

/**
 * Borrows or returns a book. The commands are gated by the Plus audience on the server; RequireAvailable asks the
 * server what is available to the caller, so members without Plus see a hint instead of a button that would fail.
 */
export function LoanButton({ bookId, onLoan }: { bookId: Guid; onLoan: boolean }) {
    const identity = useIdentity();
    const [borrow] = BorrowBook.use({ bookId, borrower: identity.name || identity.id });
    const [giveBack] = ReturnBook.use({ bookId });
    const [message, setMessage] = useState('');
    const run = async (command: BorrowBook | ReturnBook) => {
        const result = await command.execute();
        setMessage(result.isSuccess ? '' : result.validationResults.map(item => item.message).join(' '));
    };

    return <RequireAvailable part={onLoan ? ReturnBook : BorrowBook} unavailable={<span className="plus-only">Plus members borrow</span>}>
        <button type="button" onClick={() => void run(onLoan ? giveBack : borrow)}>{onLoan ? 'Return' : 'Borrow'}</button>
        {message && <span className="plus-only">{message}</span>}
    </RequireAvailable>;
}
