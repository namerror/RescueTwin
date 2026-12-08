/// <reference types="vite/client" />
import { browserTracingIntegration, init, logger } from '@sentry/browser';

const dsn = import.meta.env.VITE_SENTRY_DSN;

if (dsn) {
  init({
    dsn,
    environment: import.meta.env.MODE,
    release: import.meta.env.VITE_SENTRY_RELEASE || undefined,
    integrations: [browserTracingIntegration()],
    tracesSampleRate: import.meta.env.DEV ? 1 : 0.1,
    tracePropagationTargets: [/^\/api(?:\/|$)/],
    dataCollection: {
      userInfo: false,
      urlQueryParams: { allow: [] },
    },
    beforeBreadcrumb: () => null,
  });
  logger.info('RescueTwin workbench started');
}
