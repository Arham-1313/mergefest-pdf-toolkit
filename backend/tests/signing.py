"""A made-up certificate authority and signer for the signature tests. No real certificates."""

import datetime as dt
import io
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from asn1crypto import keys as asn1_keys
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import signers, timestamps
from pyhanko_certvalidator.registry import SimpleCertificateStore

DAY = dt.timedelta(days=1)


def now():
    return dt.datetime.now(dt.timezone.utc)


def _name(common_name, organization):
    return x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, organization),
            x509.NameAttribute(NameOID.COMMON_NAME, common_name),
        ]
    )


class Authority:
    """A root certificate that issues signers and publishes a revocation list."""

    def __init__(self, name="Test Root"):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.name = _name(name, "Test PKI")
        self.certificate = self._build(self.name, self.key.public_key(), ca=True)
        self.revoked = []
        self.crl_url = None

    def _build(self, subject, public_key, *, ca, expires=30 * DAY, timestamping=False):
        builder = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(self.name)
            .public_key(public_key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now() - 30 * DAY)
            .not_valid_after(now() + expires)
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=not ca,
                    content_commitment=not ca,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=ca,
                    crl_sign=ca,
                    encipher_only=False,
                    decipher_only=False,
                ),
                True,
            )
        )
        if timestamping:
            usage = x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING])
            builder = builder.add_extension(usage, True)
        if not ca and self.crl_url:
            point = x509.DistributionPoint(
                [x509.UniformResourceIdentifier(self.crl_url)], None, None, None
            )
            builder = builder.add_extension(x509.CRLDistributionPoints([point]), False)
        return builder.sign(self.key, hashes.SHA256())

    def signer(self, name="Asha Verma", organization="Test Institute", expires=30 * DAY):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        certificate = self._build(
            _name(name, organization), key.public_key(), ca=False, expires=expires
        )
        private = key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        signer = signers.SimpleSigner(
            signing_cert=_asn1(certificate),
            signing_key=asn1_keys.PrivateKeyInfo.load(private),
            cert_registry=SimpleCertificateStore(),
        )
        signer.serial_number = certificate.serial_number
        return signer

    def timestamper(self, moment):
        """A time-stamping service under this root that says it is `moment`."""
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        certificate = self._build(
            _name("Test Clock", "Test PKI"), key.public_key(), ca=False, timestamping=True
        )
        private = key.private_bytes(
            serialization.Encoding.DER,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        return timestamps.DummyTimeStamper(
            _asn1(certificate), asn1_keys.PrivateKeyInfo.load(private), fixed_dt=moment
        )

    def pem(self):
        return self.certificate.public_bytes(serialization.Encoding.PEM)

    def crl(self):
        builder = (
            x509.CertificateRevocationListBuilder()
            .issuer_name(self.name)
            .last_update(now() - DAY)
            .next_update(now() + DAY)
        )
        for serial in self.revoked:
            builder = builder.add_revoked_certificate(
                x509.RevokedCertificateBuilder()
                .serial_number(serial)
                .revocation_date(now() - DAY)
                .build()
            )
        crl = builder.sign(self.key, hashes.SHA256())
        return crl.public_bytes(serialization.Encoding.DER)

    def serve_crl(self, byte_delay=0, limit=None):
        """Serve the list on this machine, and point later signers at it."""
        authority = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = authority.crl()
                self.send_response(200)
                self.send_header("Content-Type", "application/pkix-crl")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not byte_delay:
                    self.wfile.write(body)
                    return
                for byte in body[:limit]:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(byte_delay)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.crl_url = f"http://127.0.0.1:{server.server_port}/test.crl"
        return server


def _asn1(certificate):
    return asn1_x509.Certificate.load(certificate.public_bytes(serialization.Encoding.DER))


def sign(pdf_bytes, signer, field="Signature1", timestamper=None):
    writer = IncrementalPdfFileWriter(io.BytesIO(pdf_bytes), strict=False)
    metadata = signers.PdfSignatureMetadata(field_name=field)
    out = signers.sign_pdf(writer, metadata, signer=signer, timestamper=timestamper)
    return out.getvalue()


def change_page(pdf_bytes):
    """Turn the first page on its side in an update added after signing."""
    writer = IncrementalPdfFileWriter(io.BytesIO(pdf_bytes), strict=False)
    reference = writer.find_page_for_modification(0)[0]
    reference.get_object()[generic.NameObject("/Rotate")] = generic.NumberObject(90)
    writer.update_container(reference.get_object())
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
