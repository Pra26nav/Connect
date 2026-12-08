import { Component, type ErrorInfo, type ReactNode } from "react";

interface ErrorBoundaryProps {
  fallbackTitle?: string;
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = {
    hasError: false,
    message: "",
  };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error.message || "Unexpected rendering error",
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("Connect UI boundary caught error:", error, info.componentStack);
  }

  private handleReset = () => {
    this.setState({ hasError: false, message: "" });
  };

  render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div className="pane-error" role="alert">
          <div>
            <strong>{this.props.fallbackTitle ?? "Something went wrong"}</strong>
            <div className="error-boundary-detail">{this.state.message}</div>
          </div>
          <button type="button" className="btn-secondary" onClick={this.handleReset}>
            Retry view
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
