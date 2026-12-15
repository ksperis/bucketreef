import { createSeed, personaIds, refreshConnectionDetails, type DemoBucket, type DemoObject, type DemoObjectVersion, type DemoState } from "./state";
import { enableDemoBrowserCors } from "./cors";

import { demoDataVersion } from "../../demo-data-version.json";
const DB_NAME = "bucketreef-demo";
const STORE = "demo";
type StoredVersion = Omit<DemoObjectVersion, "body"> & { body: ArrayBuffer; bodyType: string };
type StoredObject = Omit<DemoObject, "versions"> & { versions: StoredVersion[] };
type StoredBucket = Omit<DemoBucket, "objects"> & { objects: StoredObject[] };
type StoredState = Omit<DemoState, "buckets"> & { buckets: StoredBucket[] };
type Envelope = { demoDataVersion: number; state: StoredState };
const fileBytes = new WeakMap<Blob, ArrayBuffer>();

async function encodeState(state: DemoState): Promise<StoredState> {
  // Binary buffers also work in WebKit contexts that cannot persist Blob handles.
  return { ...state, buckets: await Promise.all(state.buckets.map(async bucket => ({
    ...bucket, objects: await Promise.all(bucket.objects.map(async object => ({
      ...object, versions: await Promise.all(object.versions.map(async version => {
        const body = fileBytes.get(version.body) ?? await version.body.arrayBuffer();
        fileBytes.set(version.body, body);
        return { ...version, body, bodyType: version.body.type };
      })),
    }))),
  }))) };
}

function decodeState(state: StoredState): DemoState {
  return { ...state, buckets: state.buckets.map(bucket => ({
    ...bucket, objects: bucket.objects.map(object => ({
      ...object, versions: object.versions.map(({ body: bytes, bodyType, ...version }) => {
        const body = new Blob([bytes], { type: bodyType });
        fileBytes.set(body, bytes);
        return { ...version, body };
      }),
    })),
  })) };
}

async function database(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function transaction<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await database();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const request = run(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error ?? new Error("Demo storage transaction aborted"));
      request.onerror = () => reject(request.error ?? new Error("Demo storage request failed"));
    });
  } finally { db.close(); }
}

export function updateAdministratorGrants(state: Pick<DemoState, "users" | "accounts" | "groups">): void {
  const administratorIds = [personaIds.admin, personaIds["ceph-admin"]];
  const accountGroupIds = new Set(state.accounts.flatMap(account => account.group_links.map(link => link.group_id)));
  for (const user of state.users.filter(user => administratorIds.includes(user.id))) {
    user.can_access_ceph_admin = user.id === personaIds["ceph-admin"];
    user.account_links = [];
    user.s3_user_links = [];

    for (const account of state.accounts) {
      account.user_links = account.user_links.filter(link => link.user_id !== user.id);
    }
    for (const group of state.groups) {
      if (accountGroupIds.has(group.id) || group.s3_user_links.length
        || (user.id === personaIds.admin && group.can_access_ceph_admin)) {
        group.user_details = group.user_details.filter(member => member.id !== user.id);
      }
    }
    user.group_details = state.groups
      .filter(group => group.user_details.some(member => member.id === user.id))
      .map(group => ({ id: group.id, name: group.name }));
  }
}

export function removeRedundantPrincipalStorageDetails(state: Pick<DemoState, "users" | "groups">): void {
  for (const principal of [...state.users, ...state.groups]) {
    Reflect.deleteProperty(principal, "account_details");
    Reflect.deleteProperty(principal, "s3_user_details");
  }
}

export function revokeAdministratorBrowserGrants(
  state: Pick<DemoState, "users" | "groups" | "accounts" | "connections">,
): void {
  const admin = state.users.find(user => user.id === personaIds.admin);
  if (!admin) return;

  admin.account_links = admin.account_links.flatMap(link =>
    link.browser_mode ? (link.manager_role || link.portal_role ? [{ ...link, browser_mode: null }] : []) : [link]);
  admin.s3_user_links = admin.s3_user_links.flatMap(link =>
    link.browser_mode ? (link.manager_access ? [{ ...link, browser_mode: null }] : []) : [link]);

  const browserGroupIds = new Set(state.accounts.flatMap(account => account.group_links
    .filter(link => link.browser_mode).map(link => link.group_id)));
  for (const account of state.accounts) {
    account.user_links = account.user_links.flatMap(link => {
      if (link.user_id !== admin.id || !link.browser_mode) return [link];
      return link.manager_role || link.portal_role ? [{ ...link, browser_mode: null }] : [];
    });
  }
  for (const connection of state.connections) {
    if (connection.is_shared) {
      connection.group_details.filter(link => link.browser_access).forEach(link => browserGroupIds.add(link.id));
      connection.user_details = connection.user_details.flatMap(link => {
        if (link.id !== admin.id || !link.browser_access) return [link];
        return link.manager_access ? [{ ...link, browser_access: false }] : [];
      });
      connection.user_count = connection.user_details.length;
    } else if (connection.created_by_user_id === admin.id) {
      connection.access_browser = false;
    }
  }
  // Grants are cumulative. Remove only Alex's membership of Browser-granting
  // groups, keeping the group itself and its other members unchanged.
  for (const group of state.groups) {
    if (browserGroupIds.has(group.id) || group.s3_user_links.some(link => link.browser_mode)) {
      group.user_details = group.user_details.filter(member => member.id !== admin.id);
    }
  }
  admin.group_details = state.groups.filter(group => group.user_details.some(member => member.id === admin.id))
    .map(group => ({ id: group.id, name: group.name }));
  refreshConnectionDetails(state);
}

export function disableManagerBrowserAssociationGrants(
  state: Pick<DemoState, "users" | "groups" | "accounts">,
): void {
  for (const principal of [...state.users, ...state.groups]) {
    for (const link of principal.account_links) {
      link.allow_manager_browser_data_access = false;
    }
    for (const link of principal.s3_user_links) {
      link.allow_manager_browser_data_access = false;
    }
  }
  for (const account of state.accounts) {
    for (const link of [...account.user_links, ...account.group_links]) {
      link.allow_manager_browser_data_access = false;
    }
  }
}

export function updateMemberGrants(state: Pick<DemoState, "users" | "accounts" | "groups" | "connections">): void {
  const member = state.users.find(user => user.id === personaIds.member);
  if (!member) return;

  member.account_links = member.account_links.filter(link => link.portal_role).map(link => ({
    ...link, manager_role: null, allow_manager_browser_data_access: false,
  }));
  member.s3_user_links = [];

  const managerGroupIds = new Set(state.accounts.flatMap(account => account.group_links
    .filter(link => link.manager_role === "account_administrator").map(link => link.group_id)));
  for (const account of state.accounts) {
    account.user_links = account.user_links.flatMap(link => {
      if (link.user_id !== member.id) return [link];
      return link.portal_role ? [{ ...link, manager_role: null, allow_manager_browser_data_access: false }] : [];
    });
  }
  for (const connection of state.connections.filter(connection => connection.access_manager)) {
    if (connection.is_shared) {
      connection.group_details.forEach(group => managerGroupIds.add(group.id));
      connection.user_details = connection.user_details.filter(user => user.id !== member.id);
      connection.user_count = connection.user_details.length;
    } else if (connection.created_by_user_id === member.id) {
      connection.access_manager = false;
    }
  }
  for (const group of state.groups) {
    if (managerGroupIds.has(group.id) || group.s3_user_links.length) {
      group.user_details = group.user_details.filter(user => user.id !== member.id);
    }
  }
  member.group_details = state.groups
    .filter(group => group.user_details.some(user => user.id === member.id))
    .map(group => ({ id: group.id, name: group.name }));
}

export async function loadState(): Promise<DemoState | null> {
  const saved = await transaction<Envelope | undefined>("readwrite", store => {
    const request = store.get("state") as IDBRequest<Envelope | undefined>;
    request.onsuccess = () => {
      const envelope = request.result;
      if (envelope?.demoDataVersion === 5) {
        updateAdministratorGrants(envelope.state);
        updateMemberGrants(envelope.state);
        envelope.demoDataVersion = 6;
      }
      if (envelope?.demoDataVersion === 6) {
        for (const bucket of envelope.state.buckets) {
          bucket.config.cors = enableDemoBrowserCors(bucket.config.cors);
        }
        envelope.demoDataVersion = 7;
      }
      if (envelope?.demoDataVersion === 7) {
        const { accounts, groups, users } = envelope.state;
        for (const account of accounts) {
          for (const link of [...account.user_links, ...account.group_links]) {
            if (link.portal_role) link.browser_mode = "portal";
          }
        }
        for (const principal of [...users, ...groups]) {
          for (const link of principal.account_links) {
            if (link.portal_role) link.browser_mode = "portal";
          }
        }
        envelope.demoDataVersion = 8;
      }
      if (envelope?.demoDataVersion === 8) {
        for (const principal of [...envelope.state.users, ...envelope.state.groups]) {
          for (const link of principal.s3_user_links) {
            link.manager_access ??= true;
          }
        }
        envelope.demoDataVersion = 9;
      }
      if (envelope?.demoDataVersion === 9) {
        const { connections } = envelope.state;
        for (const connection of connections) {
          for (const link of [...connection.user_details, ...connection.group_details]) {
            link.manager_access ??= true;
            link.browser_access ??= false;
          }
        }
        refreshConnectionDetails(envelope.state);
        envelope.demoDataVersion = 10;
        store.put(envelope, "state");
      }
      if (envelope?.demoDataVersion === 10) {
        disableManagerBrowserAssociationGrants(envelope.state);
        envelope.demoDataVersion = 11;
      }
      if (envelope?.demoDataVersion === 11) {
        removeRedundantPrincipalStorageDetails(envelope.state);
        envelope.demoDataVersion = 12;
        store.put(envelope, "state");
      }
      if (envelope?.demoDataVersion === 12) {
        revokeAdministratorBrowserGrants(envelope.state);
        envelope.demoDataVersion = 13;
        store.put(envelope, "state");
      }
    };
    return request;
  });
  if (saved && saved.demoDataVersion !== demoDataVersion) return null;
  if (saved) return decodeState(saved.state);
  const state = createSeed();
  await saveState(state);
  return state;
}
export async function saveState(state: DemoState): Promise<void> {
  const encoded = await encodeState(state);
  await transaction("readwrite", store => store.put({ demoDataVersion, state: encoded } satisfies Envelope, "state"));
}
export async function resetState(): Promise<void> { await saveState(createSeed()); }
