"""templates/secrets/infisical: the optional self-hosting example keeps its promises (static checks, no Docker).

The example is only read here. Nothing is started, and no value is generated.
"""
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)

import yaml  # noqa: E402  (the core's own dependency)

EXAMPLE = lf.REPO / 'templates' / 'secrets' / 'infisical'
COMPOSE = EXAMPLE / 'compose.yaml'
ENV_EXAMPLE = EXAMPLE / 'env.example'
# Both languages (X.ko.md is the source, X.md its translation), each with the sentence that says init leaves it alone.
DOCS = (lf.REPO / 'docs' / 'secrets-infisical.ko.md', lf.REPO / 'docs' / 'secrets-infisical.md')
READMES = ((lf.REPO / 'README.ko.md', '`init`은 이것을 띄우지 않습니다'), (lf.REPO / 'README.md', '`init` does not start it'))
SECRET_NAMES = ('ENCRYPTION_KEY', 'AUTH_SECRET', 'POSTGRES_PASSWORD')
# ${NAME:?message}: Compose refuses to start when the variable is unset or empty.
REQUIRED = re.compile(r'\$\{(ENCRYPTION_KEY|AUTH_SECRET|POSTGRES_PASSWORD):\?[^}]+\}')


@unittest.skipUnless(COMPOSE.is_file() and ENV_EXAMPLE.is_file(), 'the secrets example is not part of this copy')
class InfisicalExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = COMPOSE.read_text(encoding='utf-8')
        cls.compose = yaml.safe_load(cls.text)
        cls.services = cls.compose['services']

    def test_three_services_and_named_volumes(self):
        self.assertEqual(sorted(self.services), ['db', 'infisical', 'redis'])
        self.assertEqual(sorted(self.compose['volumes']), ['pg_data', 'redis_data'])
        # Data lives in Docker volumes, never in a folder beside the file (which may sit inside a hub).
        for name, service in self.services.items():
            for volume in service.get('volumes', []):
                with self.subTest(service=name, volume=volume):
                    self.assertRegex(volume, r'^(pg_data|redis_data):/')

    def test_every_image_is_pinned(self):
        for name, service in self.services.items():
            image = service['image']
            with self.subTest(service=name, image=image):
                repository, _, tag = image.rpartition(':')
                self.assertTrue(repository and tag, 'an image without a tag follows latest')
                self.assertNotEqual(tag, 'latest')
                self.assertRegex(tag, r'\d')
        self.assertRegex(self.services['infisical']['image'], r'^infisical/infisical:v\d+\.\d+\.\d+$')

    def test_only_the_server_is_published_and_only_on_loopback(self):
        self.assertEqual(self.services['infisical']['ports'], ['127.0.0.1:${INFISICAL_PORT:-8080}:8080'])
        for name in ('db', 'redis'):
            with self.subTest(service=name):
                self.assertNotIn('ports', self.services[name])

    def test_outbound_reporting_is_off(self):
        environment = self.services['infisical']['environment']
        self.assertEqual(environment['TELEMETRY_ENABLED'], 'false')
        self.assertEqual(environment['DISABLE_UPDATE_CHECK'], 'true')

    def test_secrets_come_from_the_environment_file_and_are_required(self):
        environment = self.services['infisical']['environment']
        self.assertRegex(environment['ENCRYPTION_KEY'], r'^%s$' % REQUIRED.pattern)
        self.assertRegex(environment['AUTH_SECRET'], r'^%s$' % REQUIRED.pattern)
        self.assertRegex(environment['DB_CONNECTION_URI'], r'^postgres://infisical:%s@db:5432/infisical$' % REQUIRED.pattern)
        self.assertRegex(self.services['db']['environment']['POSTGRES_PASSWORD'], r'^%s$' % REQUIRED.pattern)
        # Every mention of a secret name in a value position is such a reference: no literal value is in the file.
        for name in SECRET_NAMES:
            for line in self.text.splitlines():
                if line.lstrip().startswith('#') or name not in line:
                    continue
                with self.subTest(name=name, line=line.strip()):
                    self.assertIn('${%s:?' % name, line)
        self.assertNotIn('env_file', self.text)

    def test_env_example_names_the_values_and_holds_none(self):
        assigned = {}
        for line in ENV_EXAMPLE.read_text(encoding='utf-8').splitlines():
            if line.strip() and not line.lstrip().startswith('#'):
                key, _, value = line.partition('=')
                assigned[key] = value
        self.assertEqual(sorted(assigned), sorted(SECRET_NAMES + ('INFISICAL_PORT',)))
        self.assertEqual(set(assigned.values()), {''})

    @unittest.skipUnless(DOCS[1].is_file(), 'docs are not part of this copy')
    def test_the_document_names_the_same_versions_and_files(self):
        for path in DOCS:
            doc = path.read_text(encoding='utf-8')
            for name, service in self.services.items():
                with self.subTest(document=path.name, service=name):
                    self.assertIn('`%s`' % service['image'], doc)
            with self.subTest(document=path.name):
                self.assertIn('templates/secrets/infisical/compose.yaml', doc)
                self.assertNotIn(':latest', doc)

    @unittest.skipUnless(READMES[1][0].is_file() and DOCS[1].is_file(), 'README.md is not part of this copy')
    def test_the_readme_points_to_the_example_as_optional(self):
        for (path, sentence), document in zip(READMES, DOCS):
            with self.subTest(readme=path.name):
                readme = path.read_text(encoding='utf-8')
                self.assertIn('docs/' + document.name, readme)
                self.assertIn('templates/secrets/infisical/', readme)
                self.assertIn(sentence, readme)


if __name__ == '__main__':
    unittest.main()
