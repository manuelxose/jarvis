import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { PanelApp } from './desk/PanelApp.tsx'

const rootElement = document.getElementById('root')
if (!rootElement) {
  throw new Error('root element not found')
}

createRoot(rootElement).render(
  <StrictMode>
    <PanelApp />
  </StrictMode>,
)
