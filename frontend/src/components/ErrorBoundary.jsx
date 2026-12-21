import React, { Component } from 'react';
import { AlertTriangle, RefreshCcw, ShieldAlert } from 'lucide-react';

class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null, errorInfo: null };
  }

  static getDerivedStateFromError(error) {
    // Update state so the next render will show the fallback UI.
    return { hasError: true, error };
  }

  componentDidCatch(error, errorInfo) {
    // You can also log the error to an error reporting service
    console.error("🚨 MAX OS KERNEL PANIC:", error, errorInfo);
    this.setState({ errorInfo });
  }

  handleReset = () => {
    this.setState({ hasError: false, error: null, errorInfo: null });
  };

  render() {
    if (this.state.hasError) {
      // Custom Fallback UI
      return (
        <div className="min-h-screen bg-[#030308] flex items-center justify-center p-6 font-mono text-white selection:bg-red-500/30">
          <div className="scanline-grid fixed inset-0 pointer-events-none opacity-20" />
          
          <div className="relative z-10 max-w-2xl w-full">
            <div className="glass-base p-8 border-red-500/30 neon-border overflow-hidden">
              <div className="flex items-start gap-6">
                <div className="p-4 rounded-2xl bg-red-500/10 border border-red-500/30 animate-pulse">
                  <AlertTriangle size={32} className="text-red-500" />
                </div>
                
                <div className="space-y-4">
                  <div>
                    <h1 className="text-2xl font-bold tracking-tighter text-red-500 flex items-center gap-2">
                       <ShieldAlert size={24} /> KERNEL_PANIC: RENDER_FAILURE
                    </h1>
                    <p className="text-sm opacity-60 mt-2 leading-relaxed">
                      The MAX OS UI core has encountered an unhandled exception. The system has been quarantined to prevent memory corruption.
                    </p>
                  </div>

                  <div className="bg-black/50 p-4 rounded-xl border border-white/5 font-mono text-xs overflow-auto max-h-[200px] custom-scroll">
                    <div className="text-red-400 mb-2 font-bold">Trace: {this.state.error?.toString()}</div>
                    <pre className="opacity-40 whitespace-pre-wrap">
                      {this.state.errorInfo?.componentStack}
                    </pre>
                  </div>

                  <div className="flex gap-4 pt-4">
                    <button
                      onClick={this.handleReset}
                      className="glass-interactive px-6 py-3 rounded-full flex items-center gap-2 border-emerald-500/30 text-emerald-400 hover:bg-emerald-500/10 transition-all font-bold text-xs tracking-widest uppercase"
                    >
                      <RefreshCcw size={16} /> Hot-Reload UI
                    </button>
                    
                    <button
                      onClick={() => window.location.reload()}
                      className="glass-base px-6 py-3 rounded-full opacity-60 hover:opacity-100 transition-all text-xs tracking-widest uppercase border-white/10"
                    >
                      Force Cold Reboot
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

export default ErrorBoundary;
