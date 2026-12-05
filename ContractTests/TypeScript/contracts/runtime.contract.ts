// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

// Runtime contract: the published @cratis/arc client, driven through the generated proxies, against the fixture
// application served by Arc for Python (ContractTests/server.py). ARC_PYTHON_ORIGIN names the running server.

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Globals, ObservableQueryTransferMode } from '@cratis/arc';
import { IdentityProvider } from '@cratis/arc/identity';
import { Paging, QueryHttpMethod, type QueryResult, QueryTransportMethod, resetSharedMultiplexer, SortDirection, Sorting } from '@cratis/arc/queries';
import { DateOnly, Guid, TimeOnly, TimeSpan } from '@cratis/fundamentals';
import { Category } from '../generated/Catalog/Concepts';
import { AllProducts, ById, Count, ObserveAll, Product, Search } from '../generated/Catalog/Listing';
import { AdjustStock, Price, RegisterProduct } from '../generated/Catalog/Registration';
import { UserDetails } from '../generated/Identity/Details';

const origin = process.env.ARC_PYTHON_ORIGIN;
if (!origin) {
    throw new Error('ARC_PYTHON_ORIGIN must identify the running Arc for Python contract server.');
}

Globals.origin = origin;
Globals.apiBasePath = '';
Globals.queryHttpMethod = QueryHttpMethod.Get;
Globals.queryDirectMode = false;
Globals.queryTransportMethod = QueryTransportMethod.WebSocket;
Globals.queryCacheRetentionMs = 0;
// Snapshots on every emission, so each push carries the whole result.
Globals.observableQueryTransferMode = ObservableQueryTransferMode.Full;

function principal(roles: string[]): Record<string, string> {
    const value = { identityProvider: 'aad', userId: 'ada@example.com', userDetails: 'Ada', userRoles: roles, claims: [] };
    return { 'x-ms-client-principal': Buffer.from(JSON.stringify(value)).toString('base64') };
}

function product(name: string): RegisterProduct {
    const command = new RegisterProduct();
    command.sku = 'ABC-1234';
    command.name = name;
    command.category = Category.software;
    const price = new Price();
    price.amount = 10;
    price.currency = 'NOK';
    command.price = price;
    command.quantity = 3;
    command.released = DateOnly.from(2026, 1, 1);
    command.opensAt = TimeOnly.from(8, 30, 0, 0);
    command.warranty = TimeSpan.parse('08:00:00');
    command.labels = ['new'];
    return command;
}

test('Arc for Python serves the generated proxies', async (t) => {
    let registered: Guid | undefined;

    await t.test('a command executes and returns its typed response', async () => {
        const result = await product('Widget').execute();
        assert.equal(result.isSuccess, true, JSON.stringify(result));
        assert.ok(result.response instanceof Guid, 'the response hydrates as a Guid');
        registered = result.response;
    });

    await t.test('the generated validator rejects before the network', async () => {
        const command = product('W');
        command.sku = 'nope';
        const result = await command.execute();
        assert.equal(result.isValid, false);
        const members = result.validationResults.flatMap(v => v.members);
        assert.ok(members.includes('name') && members.includes('sku'), JSON.stringify(members));
    });

    await t.test('the server validates what the client does not', async () => {
        const command = product('Gadget');
        command.price.currency = 'NORWEGIAN KRONE';
        const result = await command.execute();
        assert.equal(result.isValid, false, JSON.stringify(result));
        assert.ok(result.validationResults.some(v => v.members.some(m => m.toLowerCase().includes('currency'))));
    });

    await t.test('roles from the proxy match the server', async () => {
        const command = new AdjustStock();
        command.productId = Guid.create();
        command.delta = 1;
        assert.deepEqual(command.roles, ['Admin', 'Stock']);
        const anonymous = await command.execute();
        assert.equal(anonymous.isAuthorized, false);
        command.setHttpHeadersCallback(() => principal(['Stock']));
        const allowed = await command.execute();
        assert.equal(allowed.isSuccess, true, JSON.stringify(allowed));
    });

    await t.test('a query returns hydrated models', async () => {
        const result = await new AllProducts().perform();
        assert.equal(result.isSuccess, true, JSON.stringify(result));
        assert.ok(result.data[0] instanceof Product);
        assert.ok(result.data[0].id instanceof Guid);
        assert.equal(result.data[0].category, Category.software);
    });

    await t.test('a GET query with an argument returns one model', async () => {
        assert.ok(registered);
        const result = await new ById().perform({ id: registered });
        assert.equal(result.isSuccess, true, JSON.stringify(result));
        assert.equal(result.data.name, 'Widget');
    });

    await t.test('parameters, paging and sorting reach the server', async () => {
        await product('Widget Pro').execute();
        const query = new Search();
        query.paging = new Paging(0, 1);
        query.sorting = new Sorting('name', SortDirection.descending);
        const result = await query.perform({ term: 'wid' });
        assert.equal(result.isSuccess, true, JSON.stringify(result));
        assert.equal(result.data.length, 1);
        assert.equal(result.data[0].name, 'Widget Pro');
        assert.equal(result.paging.totalItems, 2);
    });

    await t.test('a role-protected scalar query', async () => {
        const anonymous = await new Count().perform();
        assert.equal(anonymous.isAuthorized, false);
        const query = new Count();
        query.setHttpHeadersCallback(() => principal(['Admin']));
        const result = await query.perform();
        assert.equal(result.isSuccess, true, JSON.stringify(result));
        assert.equal(result.data, 2);
    });

    await t.test('an observable query pushes updates over the WebSocket hub', async () => {
        resetSharedMultiplexer();
        const seen: number[] = [];
        const result = await new Promise<QueryResult<Product[]>>((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error(`No update was pushed (saw ${JSON.stringify(seen)}).`)), 8000);
            const subscription = new ObserveAll().subscribe((r: QueryResult<Product[]>) => {
                seen.push(r.data.length);
                if (seen.length === 1) {
                    void product('Live').execute();
                }
                if (seen.length >= 2 && r.data.length > seen[0]) {
                    clearTimeout(timer);
                    subscription.unsubscribe();
                    resolve(r);
                }
            });
        });
        assert.ok(result.data.some(p => p.name === 'Live'));
        resetSharedMultiplexer();
    });

    await t.test('the identity details hydrate into the generated type', async () => {
        IdentityProvider.clearCache();
        IdentityProvider.setOrigin(origin);
        IdentityProvider.setApiBasePath('');
        IdentityProvider.setHttpHeadersCallback(() => principal(['Admin']));
        const identity = await IdentityProvider.getCurrent(UserDetails);
        assert.equal(identity.isSet, true);
        assert.ok(identity.details instanceof UserDetails);
        assert.equal(identity.details.displayName, 'Ada');
    });
});
