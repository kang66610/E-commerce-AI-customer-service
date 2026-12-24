export type StoreProduct = {
  sku: string
  name: string
  category: string
  brand: string | null
  price_cents: number
  in_stock: boolean
  sold_units: number
  description: string
  stock_qty: number
  attributes: Record<string, string>
}

export type StorePage = {
  items: StoreProduct[]
  total: number
  next_offset: number | null
  has_more: boolean
}

export type CategoryCount = { category: string; count: number }

export function attributeSummary(product: StoreProduct, limit = 2) {
  return Object.entries(product.attributes).slice(0, limit).map(([key, value]) => `${key} ${value}`).join(' · ')
}
