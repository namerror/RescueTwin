"""Sentry configuration shared by the local Python entry points."""

import os

import sentry_sdk
from sentry_sdk.integrations.fastapi import FastApiIntegration
from sentry_sdk.integrations.starlette import StarletteIntegration


def initialize(component, *, fastapi=False):
    dsn = os.environ.get('SENTRY_DSN')
    if not dsn:
        return False
    environment = os.environ.get('SENTRY_ENVIRONMENT', 'development')
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        traces_sample_rate=1.0 if environment == 'development' else 0.1,
        integrations=[StarletteIntegration(), FastApiIntegration()] if fastapi else [],
        default_integrations=False,
        auto_enabling_integrations=False,
        data_collection={
            'user_info': False,
            'http_bodies': [],
            'http_headers': {'request': {'mode': 'allowlist', 'terms': []}},
            'cookies': {'mode': 'allowlist', 'terms': []},
            'url_query_params': {'mode': 'allowlist', 'terms': []},
            'stack_frame_variables': False,
        },
    )
    sentry_sdk.get_global_scope().set_tag('component', component)
    return True
