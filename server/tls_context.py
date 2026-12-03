"""TLS trust for verified outbound HTTPS on the owner Mac."""
import os
import ssl
import sys


def client_tls_context():
    context = ssl.create_default_context()
    if sys.platform == 'darwin':
        paths = ssl.get_default_verify_paths()
        explicit_trust = paths.openssl_cafile_env in os.environ or paths.openssl_capath_env in os.environ
        if not paths.cafile and not paths.capath and not explicit_trust:
            context.load_verify_locations(cafile='/etc/ssl/cert.pem')
    return context
