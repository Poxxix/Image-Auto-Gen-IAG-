import * as React from "react"
import { WarningCircle, ArrowsClockwise, Copy, Check } from "@phosphor-icons/react"

interface StudioErrorBoundaryProps {
  children: React.ReactNode
}

interface StudioErrorBoundaryState {
  hasError: boolean
  errorMessage: string
  errorStack: string
  copied: boolean
}

export class StudioErrorBoundary extends React.Component<
  StudioErrorBoundaryProps,
  StudioErrorBoundaryState
> {
  constructor(props: StudioErrorBoundaryProps) {
    super(props)
    this.state = {
      hasError: false,
      errorMessage: "",
      errorStack: "",
      copied: false,
    }
  }

  static getDerivedStateFromError(error: Error): Partial<StudioErrorBoundaryState> {
    return {
      hasError: true,
      errorMessage: error?.message || "Unexpected Studio UI error.",
      errorStack: error?.stack || "",
    }
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    const compStack = info?.componentStack || ""
    if (compStack) {
      this.setState((prev) => ({
        errorStack: prev.errorStack
          ? `${prev.errorStack}\n\nComponent Stack:${compStack}`
          : `Component Stack:${compStack}`,
      }))
    }
    console.error("StudioErrorBoundary caught render error:", error, info)
  }

  handleCopyError = async () => {
    const text = [
      `Error: ${this.state.errorMessage}`,
      this.state.errorStack ? `\n${this.state.errorStack}` : "",
    ].join("\n")
    try {
      await navigator.clipboard.writeText(text)
      this.setState({ copied: true })
      window.setTimeout(() => this.setState({ copied: false }), 2000)
    } catch {
      // ignore clipboard errors
    }
  }

  handleReload = () => {
    window.location.reload()
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children
    }

    return (
      <div className="flex min-h-screen w-full items-center justify-center bg-[#121212] p-6 text-[#F5F5F5]">
        <div className="w-full max-w-xl rounded-lg border border-[#2E2E2E] bg-[#1C1C1C] p-6 shadow-xl">
          <div className="flex items-start gap-3">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-md border border-[#EF4444]/35 bg-[#EF4444]/10 text-[#FCA5A5]">
              <WarningCircle size={20} weight="fill" />
            </span>
            <div className="min-w-0 flex-1">
              <h1 className="text-base font-semibold text-[#F5F5F5]">
                Main interface encountered a rendering error
              </h1>
              <p className="mt-1 text-xs text-[#A3A3A3]">
                Your exported images and job state on disk remain safe. Copy this error details or reload the Studio UI.
              </p>
            </div>
          </div>

          <div className="mt-4 rounded-md border border-[#2E2E2E] bg-[#121212] p-3 font-mono-tech text-xs text-[#FCA5A5] break-words">
            {this.state.errorMessage}
          </div>

          {this.state.errorStack && (
            <details className="mt-3 rounded-md border border-[#2E2E2E] bg-[#171717] px-3 py-2">
              <summary className="cursor-pointer text-xs font-medium text-[#A3A3A3] hover:text-[#F5F5F5]">
                Show technical stack trace
              </summary>
              <pre className="mt-2 max-h-56 overflow-auto whitespace-pre-wrap break-all font-mono-tech text-[11px] leading-relaxed text-[#A3A3A3]">
                {this.state.errorStack}
              </pre>
            </details>
          )}

          <div className="mt-5 flex flex-wrap items-center justify-end gap-2 border-t border-[#2E2E2E] pt-4">
            <button
              type="button"
              onClick={this.handleCopyError}
              className="inline-flex h-9 items-center gap-1.5 rounded-md border border-[#383838] bg-[#262626] px-3.5 text-xs font-medium text-[#F5F5F5] hover:border-[#525252] cursor-pointer"
            >
              {this.state.copied ? <Check size={14} weight="bold" /> : <Copy size={14} />}
              {this.state.copied ? "Copied" : "Copy Error"}
            </button>
            <button
              type="button"
              onClick={this.handleReload}
              className="inline-flex h-9 items-center gap-1.5 rounded-md bg-[#FAFAFA] px-4 text-xs font-semibold text-[#121212] hover:bg-[#E5E5E5] cursor-pointer"
            >
              <ArrowsClockwise size={14} weight="bold" />
              Reload Studio
            </button>
          </div>
        </div>
      </div>
    )
  }
}
