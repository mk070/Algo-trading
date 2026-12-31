import React from 'react';
import ReactDOM from 'react-dom/client';
import { App } from './App';
import './index.css';

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);


// Register a notification-only worker; no offline/API cache and no permission prompt.
if (window.isSecureContext && "serviceWorker" in navigator) {
  void navigator.serviceWorker.register("/nitiarc-push-sw.js", {scope: "/"}).catch(() => undefined);
}
