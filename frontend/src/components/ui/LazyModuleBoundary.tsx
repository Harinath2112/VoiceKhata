import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertCircle, Home, RefreshCw } from 'lucide-react';
import { Button } from './Button';
import { Card } from './Card';

interface Props {
  fallbackMessage: string;
  retryLabel: string;
  homeLabel?: string;
  resetKey: string;
  onRetry?: () => void;
  onNavigateHome?: () => void;
  children: ReactNode;
}

interface State {
  hasError: boolean;
}

/**
 * Isolates lazy-loaded module failures without forcing a full page reload,
 * preserving active authentication, shop context, and pending confirmations.
 */
export class LazyModuleBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: Props) {
    if (prevProps.resetKey !== this.props.resetKey && this.state.hasError) {
      this.setState({ hasError: false });
    }
  }

  componentDidCatch(_error: Error, _info: ErrorInfo) {
    // Intentionally suppressed; user can retry mounting the module safely.
  }

  render() {
    if (this.state.hasError) {
      return (
        <Card className="border-red-200 bg-red-50/60 p-6 text-center">
          <AlertCircle className="mx-auto h-7 w-7 text-red-600" aria-hidden="true" />
          <p className="mt-2 text-sm font-bold text-red-900">{this.props.fallbackMessage}</p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => {
                this.props.onRetry?.();
                this.setState({ hasError: false });
              }}
            >
              <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              {this.props.retryLabel}
            </Button>
            {this.props.onNavigateHome && this.props.homeLabel && (
              <Button type="button" variant="primary" size="sm" onClick={this.props.onNavigateHome}>
                <Home className="h-3.5 w-3.5" aria-hidden="true" />
                {this.props.homeLabel}
              </Button>
            )}
          </div>
        </Card>
      );
    }
    return this.props.children;
  }
}
