type Config = { dsn?: string; environment?: string; release?: string };
let sdk: typeof import('@sentry/browser') | undefined;

export async function startMonitoring() {
  const config: Config = await fetch('/api/monitoring', { signal: AbortSignal.timeout(2000) })
    .then(response => response.ok ? response.json() : {})
    .catch(() => ({}));
  if (!config.dsn) return;

  const controlRoute = /^\/api\/(?:floors|launch|stop)$/;
  const sentry = await import('@sentry/browser');
  sentry.init({
    ...config,
    integrations: [sentry.browserTracingIntegration({
      shouldCreateSpanForRequest: url => controlRoute.test(new URL(url, location.href).pathname),
      ignoreResourceSpans: ['resource.other'],
    })],
    tracesSampleRate: config.environment === 'development' ? 1 : 0.1,
    tracePropagationTargets: [controlRoute],
    dataCollection: {
      userInfo: false,
      urlQueryParams: { allow: [] },
    },
    beforeBreadcrumb: () => null,
  });
  sdk = sentry;
  sentry.logger.info('RescueTwin browser viewer started');
}

export function reportViewerError(error: unknown) {
  sdk?.captureException(error);
}
