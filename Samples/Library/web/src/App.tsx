// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import { useState } from 'react';
import { Arc } from '@cratis/arc.react';
import { AvailabilityProvider } from '@cratis/arc.react/availability';
import { CratisComponentsProvider } from '@cratis/components';
import { AuthorCatalog } from '../../features/authors/listing/AuthorCatalog';
import { demoUsers, signIn } from './signIn';

export function App() {
    const [userId, setUserId] = useState('ada');
    const user = demoUsers.find(candidate => candidate.id === userId);
    // Set during render, so the cookie is in place before Arc opens its query connections in the effects below.
    const headers = signIn(user);

    return <>
        <div className="toolbar">
            <label>Signed in as{' '}
                <select value={userId} onChange={event => setUserId(event.target.value)}>
                    {demoUsers.map(candidate => <option key={candidate.id} value={candidate.id}>{candidate.name}</option>)}
                    <option value="">Nobody</option>
                </select>
            </label>
        </div>
        {/* A new Arc context per user: queries and their connections capture the identity they start with. */}
        <Arc key={userId} development={true} httpHeadersCallback={() => headers}>
            <AvailabilityProvider>
                <CratisComponentsProvider value={{ locale: 'en-US' }} toaster>
                    <main>
                        <header>
                            <span className="eyebrow">CRATIS · ARC FOR PYTHON</span>
                            <h1>The Library</h1>
                            <p>Make room for a new story. Register an author, then fill their shelf. Plus members borrow books.</p>
                        </header>
                        <AuthorCatalog />
                    </main>
                </CratisComponentsProvider>
            </AvailabilityProvider>
        </Arc>
    </>;
}
