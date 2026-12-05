// Copyright (c) Cratis. All rights reserved.
// Licensed under the MIT license. See LICENSE file in the project root for full license information.
import { ObservableQueryTransferMode } from '@cratis/arc';
import { QueryTransportMethod } from '@cratis/arc/queries';
import { useIdentity } from '@cratis/arc.react/identity';
import { IdentityDetails } from '../../features/identity';
import { demoUsers, saveSettings, tenants, type Settings } from './settings';

/** Transport, connection count, direct mode, transfer mode, tenant and sign-in. Changing one reloads the page. */
export function Toolbar({ settings }: { settings: Settings }) {
    const identity = useIdentity<IdentityDetails>(IdentityDetails);
    const change = (values: Partial<Settings>) => saveSettings({ ...settings, ...values });
    return <header>
        <strong>Arc for Python · Showcase</strong>
        <label>Transport <select value={settings.transport} onChange={event => change({ transport: event.target.value as QueryTransportMethod })}>
            <option value={QueryTransportMethod.WebSocket}>WebSocket</option>
            <option value={QueryTransportMethod.ServerSentEvents}>Server-Sent Events</option>
        </select></label>
        <label>Connections <select value={settings.connections} onChange={event => change({ connections: Number(event.target.value) })}>
            {[1, 2, 4].map(count => <option key={count} value={count}>{count}</option>)}
        </select></label>
        <label><input type="checkbox" checked={settings.direct} onChange={event => change({ direct: event.target.checked })} /> Direct</label>
        <label>Transfer <select value={settings.transfer} onChange={event => change({ transfer: event.target.value as ObservableQueryTransferMode })}>
            <option value={ObservableQueryTransferMode.Full}>Full</option>
            <option value={ObservableQueryTransferMode.Delta}>Delta</option>
        </select></label>
        <label>Tenant <select value={settings.tenant} onChange={event => change({ tenant: event.target.value })}>
            {tenants.map(tenant => <option key={tenant.id} value={tenant.id}>{tenant.name}</option>)}
        </select></label>
        <label>User <select value={settings.user} onChange={event => change({ user: event.target.value })}>
            <option value="">Anonymous</option>
            {demoUsers.map(user => <option key={user.id} value={user.id}>{user.name}</option>)}
        </select></label>
        <span className="identity">{identity.isSet ? `${identity.details.displayName} (${identity.details.tenant})` : 'Signed out'}</span>
    </header>;
}
