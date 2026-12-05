// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.

// Compile-time contract: the generated proxies are usable the way an application uses them. Never executed;
// `tsc --noEmit` failing is the signal.

import { DateOnly, Guid, TimeOnly, TimeSpan } from '@cratis/fundamentals';
import { Availability, Category } from '../generated/Catalog/Concepts';
import { AllProducts, ById, Count, Names, ObserveAll, ObserveByCategory, Product, Search, type SearchParameters } from '../generated/Catalog/Listing';
import { AdjustStock, Dimensions, Price, Receipt, RegisterMany, RegisterProduct, type IRegisterProduct } from '../generated/Catalog/Registration';
import { CatalogStatistics, ForDay, Observe } from '../generated/Catalog/Statistics';
import { UserDetails } from '../generated/Identity/Details';

type Equal<A, B> = (<T>() => T extends A ? 1 : 2) extends (<T>() => T extends B ? 1 : 2) ? true : false;
function expectType<T extends true>(): T | undefined { return undefined; }

export function commands(): void {
    const register = new RegisterProduct();
    register.sku = 'ABC-1234';
    register.name = 'Widget';
    register.category = Category.servicePlan;
    register.availability = Availability.backOrdered;
    register.price = new Price();
    register.price.amount = 10;
    register.dimensions = undefined;
    register.released = DateOnly.from(2026, 1, 1);
    register.opensAt = TimeOnly.from(8, 30, 0, 0);
    register.warranty = TimeSpan.parse('365.00:00:00');
    register.labels = ['new'];
    register.attributes = { weight: 3 };
    const values: IRegisterProduct = { name: 'Widget', nickname: undefined };
    void values;
    void register.execute().then(result => {
        expectType<Equal<typeof result.response, Guid | undefined>>();
    });

    const many = new RegisterMany();
    many.products = [];
    void many.execute().then(result => {
        expectType<Equal<typeof result.response, Receipt[] | undefined>>();
    });

    const adjust = new AdjustStock();
    adjust.productId = Guid.create();
    adjust.delta = -1;
    const roles: string[] = adjust.roles;
    void roles;
    void Dimensions;
}

export async function queries(): Promise<void> {
    const all = new AllProducts();
    const products = await all.perform();
    const first: Product | undefined = products.data[0];
    void first;
    void AllProducts.sortBy.name;
    void all.sortBy.rating.ascending;

    const byId = new ById();
    const one = await byId.perform({ id: Guid.create() });
    expectType<Equal<typeof one.data, Product>>();

    const args: SearchParameters = { term: 'wid' };
    const found = await new Search().perform(args);
    expectType<Equal<typeof found.data, Product[]>>();

    const count = await new Count().perform();
    expectType<Equal<typeof count.data, number>>();
    const names = await new Names().perform();
    expectType<Equal<typeof names.data, string[]>>();

    const statistics = await new ForDay().perform({ day: DateOnly.from(2026, 1, 1) });
    expectType<Equal<typeof statistics.data, CatalogStatistics>>();
    const perCategory: Record<string, number> = statistics.data.perCategory;
    void perCategory;

    const observable = new ObserveAll();
    const subscription = observable.subscribe(result => {
        expectType<Equal<typeof result.data, Product[]>>();
    });
    subscription.unsubscribe();
    new ObserveByCategory().subscribe(() => {}, { category: Category.hardware }).unsubscribe();
    new Observe().subscribe(result => {
        expectType<Equal<typeof result.data, CatalogStatistics>>();
    }).unsubscribe();
}

export const hooks = [
    AllProducts.use,
    AllProducts.useWithPaging,
    Search.use,
    ObserveAll.useChangeStream,
    ObserveByCategory.useWithPaging,
    Observe.use,
    RegisterProduct.use,
    ById.when,
];

export const details: UserDetails = new UserDetails();
details.displayName = 'Ada';
