import Home from './pages/Home';
import ErrorBoundary from './components/ErrorBoundary';
import { PerformanceProvider } from './state/PerformanceProvider';
import './styles/globals.css';

function App() {
  return (
    <div className="MayaApp">
      <ErrorBoundary>
        <PerformanceProvider> 
          <Home />
        </PerformanceProvider>
      </ErrorBoundary>
    </div>
  );
}

export default App;
