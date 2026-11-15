#!/usr/bin/env python3
"""Run the authenticated admin UI independently from the AI worker."""
import argparse
import logging
import os
from vps.admin import AdminApp


def main():
    parser = argparse.ArgumentParser(description='中育 AI 管理后台')
    parser.add_argument('--data-dir', default=os.environ.get('ZY_DATA_DIR', '/var/lib/zhongyu-ai'))
    parser.add_argument('--origin', default=os.environ.get('ADMIN_PUBLIC_ORIGIN', 'http://127.0.0.1:8080'))
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8080)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--setup-link', action='store_true')
    group.add_argument('--reset-access', action='store_true')
    args = parser.parse_args()
    os.umask(0o077)
    app = AdminApp(args.data_dir, args.origin)
    if args.setup_link or args.reset_access:
        print(app.setup_link(reset=args.reset_access))
        return
    if args.host not in ('127.0.0.1', 'localhost', '::1') and not app.secure:
        raise SystemExit('External bind requires an HTTPS public origin')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    from waitress import serve
    proxy = os.environ.get('ADMIN_TRUSTED_PROXY')
    proxy_options = ({'trusted_proxy': proxy, 'trusted_proxy_headers': {'x-forwarded-host', 'x-forwarded-proto'}}
                     if proxy else {})
    serve(app, host=args.host, port=args.port, threads=4, channel_timeout=30,
          max_request_body_size=65536, max_request_header_size=16384,
          expose_tracebacks=False, clear_untrusted_proxy_headers=True, **proxy_options)


if __name__ == '__main__':
    main()
