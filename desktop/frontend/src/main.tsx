import { lazy, StrictMode, Suspense } from 'react';
import { createRoot } from 'react-dom/client';
import { isStartupWindow } from './api/tauri';
import { StartupSplash } from './features/startup/StartupSplash';
import './index.css';

const startup = isStartupWindow();
const App = lazy(() => import('./App'));
if (startup) document.documentElement.dataset.window = 'startup';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Suspense fallback={null}>
      {startup ? <StartupSplash /> : <App />}
    </Suspense>
  </StrictMode>,
);
