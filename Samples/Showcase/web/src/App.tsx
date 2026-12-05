// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import { useState } from 'react';
import { Arc } from '@cratis/arc.react';
import { AuthenticationQueriesPage } from '../../features/authentication/AuthenticationQueriesPage';
import { ChangeStreamPage } from '../../features/change_stream/ChangeStreamPage';
import { CrossCuttingAuthorizationPage } from '../../features/cross_cutting_authorization/CrossCuttingAuthorizationPage';
import { LiveFeedPage } from '../../features/live_feed/LiveFeedPage';
import { MongoWatcherPage } from '../../features/mongo_watcher/MongoWatcherPage';
import { ObservableCollectionPage } from '../../features/observable_collection/ObservableCollectionPage';
import { ObservableCollectionWithGuidPage } from '../../features/observable_collection_with_guid/ObservableCollectionWithGuidPage';
import { ConditionalQueriesPage } from '../../features/query_showcase/ConditionalQueriesPage';
import { QueryShowcasePage } from '../../features/query_showcase/QueryShowcasePage';
import { TickerPage } from '../../features/ticker/TickerPage';
import { Toolbar } from './Toolbar';
import { identityHeaders, loadSettings } from './settings';

const pages = {
    Ticker: TickerPage,
    'Live feed': LiveFeedPage,
    'Query showcase': QueryShowcasePage,
    'Conditional queries': ConditionalQueriesPage,
    Authentication: AuthenticationQueriesPage,
    'Cross-cutting authorization': CrossCuttingAuthorizationPage,
    'Observable collection': ObservableCollectionPage,
    'Collection with Guid': ObservableCollectionWithGuidPage,
    'Change stream': ChangeStreamPage,
    MongoDB: MongoWatcherPage
};

type Page = keyof typeof pages;

const settings = loadSettings();
const headers = identityHeaders(settings);

export function App() {
    const [current, setCurrent] = useState<Page>('Ticker');
    const Current = pages[current];
    return <Arc
        development
        queryTransportMethod={settings.transport}
        queryConnectionCount={settings.connections}
        queryDirectMode={settings.direct}
        observableQueryTransferMode={settings.transfer}
        httpHeadersCallback={() => headers}>
        <Toolbar settings={settings} />
        <nav>{(Object.keys(pages) as Page[]).map(name =>
            <button key={name} aria-current={name === current} onClick={() => setCurrent(name)}>{name}</button>)}</nav>
        <main><Current /></main>
    </Arc>;
}
