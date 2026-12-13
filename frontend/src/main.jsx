import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'

function App() {
  const [connection, setConnection] = useState('Checking API connection…')

  useEffect(() => {
    const controller = new AbortController()

    async function checkConnection() {
      try {
        const response = await fetch('/api/health', { signal: controller.signal })
        if (!response.ok) throw new Error('Health request failed')

        const { status } = await response.json()
        setConnection(status === 'ok' ? 'API connected' : 'API unavailable')
      } catch {
        if (!controller.signal.aborted) setConnection('API unavailable')
      }
    }

    checkConnection()
    return () => controller.abort()
  }, [])

  return (
    <main>
      <h1>Talent Market Scout</h1>
      <p role="status">{connection}</p>
    </main>
  )
}

createRoot(document.getElementById('root')).render(<App />)
