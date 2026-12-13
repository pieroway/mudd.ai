import type { MapState } from './MapPanel'

export interface ItemView {
  id: string
  name: string
  description?: string
  quantity?: number
  location?: string
  visible_state?: string[]
  actions?: string[]
  contents?: ItemView[]
  glow_color?: string
}

export interface ClientState {
  room_id: string
  room_name: string
  inventory: ItemView[]
  visible_objects?: ItemView[]
  map?: MapState
  can_view_all_map_levels?: boolean
  can_teleport_from_map?: boolean
}

function isItemView(value: unknown, depth = 0): value is ItemView {
  if (!value || typeof value !== 'object' || depth > 8) return false
  const item = value as Partial<ItemView>
  return typeof item.id === 'string' && typeof item.name === 'string'
    && (item.description === undefined || typeof item.description === 'string')
    && (item.quantity === undefined || Number.isInteger(item.quantity) && item.quantity > 0)
    && (item.location === undefined || typeof item.location === 'string')
    && (item.glow_color === undefined || typeof item.glow_color === 'string' && /^#[0-9a-f]{6}$/i.test(item.glow_color))
    && [item.visible_state, item.actions].every(values => values === undefined
      || Array.isArray(values) && values.every(value => typeof value === 'string'))
    && (item.contents === undefined || Array.isArray(item.contents)
      && item.contents.every(child => isItemView(child, depth + 1)))
}

// Socket JSON is untrusted at runtime, even when TypeScript types match the server.
export function isClientState(value: unknown): value is ClientState {
  if (!value || typeof value !== 'object') return false
  const state = value as Partial<ClientState>
  return typeof state.room_id === 'string' && typeof state.room_name === 'string'
    && (state.can_view_all_map_levels === undefined || typeof state.can_view_all_map_levels === 'boolean')
    && (state.can_teleport_from_map === undefined || typeof state.can_teleport_from_map === 'boolean')
    && Array.isArray(state.inventory) && state.inventory.every(item => isItemView(item))
    && (state.visible_objects === undefined || Array.isArray(state.visible_objects)
      && state.visible_objects.every(item => isItemView(item)))
}

function ItemList({ items }: { items: ItemView[] }) {
  return <ul>{items.map(item => <li key={item.id} title={item.actions?.join(', ')}>
    {item.glow_color && <span className="orb-glow" style={{ color: item.glow_color }} aria-hidden="true">● </span>}
    {item.quantity && item.quantity > 1 ? `${item.quantity} × ` : ''}{item.name}
    {inventoryDetails(item)}
    {Boolean(item.contents?.length) && <ItemList items={item.contents!} />}
  </li>)}</ul>
}

function inventoryDetails(item: ItemView): string {
  const location = item.location && ![
    'inventory', 'room', 'contained_in', 'resting_on', 'hidden_under', 'attached_to',
  ].includes(item.location) ? item.location.replace(/_/g, ' ') : undefined
  const details = [location, ...(item.visible_state ?? [])].filter(Boolean)
  return details.length ? ` (${details.join(', ')})` : ''
}

export default function InventoryPanel({ state, connected }: {
  state?: ClientState; connected: boolean
}) {
  return (
    <aside id="inventory-panel" className="context-panel" aria-labelledby="inventory-heading" data-testid="inventory-panel">
      <p className="eyebrow">Your belongings</p>
      <h3 id="inventory-heading">Inventory</h3>
      {!connected ? <p role="status">Disconnected. Reconnect to refresh your inventory.</p>
        : !state ? <p role="status">Waiting for inventory…</p>
        : state.inventory.length === 0 ? <p>Your inventory is empty.</p>
        : <><p>You are carrying the following items...</p><ItemList items={state.inventory} /></>}
      <p className="panel-hint">Use take, drop, or give in the command prompt.</p>
    </aside>
  )
}
