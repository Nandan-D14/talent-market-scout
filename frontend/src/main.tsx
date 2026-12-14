import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import '@fontsource-variable/manrope'
import { createRoot } from 'react-dom/client'
import { App } from './app/app'
import './styles.css'
import './reports/report.css'

const queryClient = new QueryClient()
const root = document.getElementById('root')
if (!root) throw new Error('Missing React root element')

createRoot(root).render(
  <QueryClientProvider client={queryClient}>
    <App />
  </QueryClientProvider>,
)
