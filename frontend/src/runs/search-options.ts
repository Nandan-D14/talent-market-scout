const regions = new Intl.DisplayNames(['en'], { type: 'region' })
export const COUNTRIES = 'at au be br ca ch de es fr gb in it mx nl nz pl sg us za'
  .split(' ')
  .map((code) => ({ code, label: regions.of(code.toUpperCase()) ?? code.toUpperCase() }))
  .sort((a, b) => a.label.localeCompare(b.label))

export const CURRENCIES = ['USD', 'GBP', 'EUR', 'INR', 'CAD', 'AUD', 'SGD', 'CHF', 'NZD', 'BRL', 'MXN', 'PLN', 'ZAR'] as const
