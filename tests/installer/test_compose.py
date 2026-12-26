"""Validate generated overrides with the installed Compose parser, no daemon."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import test_config as fixture

SOURCE = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which('docker'), 'Docker CLI is unavailable')
class ComposeTest(unittest.TestCase):
    def setUp(self):
        fixture.ConfigTest.setUp(self)
        for folder in ('api', 'web'):
            shutil.copy2(SOURCE / folder / 'docker-compose.yml', self.root / folder / 'docker-compose.yml')

    def document(self, folder, optional, extra_profiles=()):
        command = ['docker', 'compose', '--project-directory', str(self.root / folder)]
        profiles = ['local-auth', *[name for name in ('outline', 'drawio') if name in optional]] if folder == 'web' else ['runtime', 'runtime-local']
        for profile in [*profiles, *extra_profiles]: command += ['--profile', profile]
        result = subprocess.run(command + ['config', '--format', 'json'], capture_output=True, text=True,
                                env=dict(os.environ, RUNTIME_SSH_AGENT_SOURCE='/tmp/installer-unused.sock'))
        # Do not print config output on failure: it contains generated credentials.
        self.assertEqual(result.returncode, 0, 'Compose rejected the generated configuration (output withheld)')
        return json.loads(result.stdout)['services']

    def test_containers_that_alerts_need_start_again_after_docker_restarts(self):
        self.config.generate()
        api, web = self.document('api', []), self.document('web', [], ['dev'])
        for service in ('python-api', 'qdrant', 'minio', 'tusd', 'neo4j'):
            self.assertEqual(api[service].get('restart'), 'unless-stopped', service)     # not `always`: `just stop` must hold
        for service in ('web', 'web-dev'):
            self.assertEqual(web[service].get('restart'), 'unless-stopped', service)

    def test_default_and_optional_services_have_valid_isolated_routes(self):
        for optional in ([], ['outline', 'drawio']):
            with self.subTest(optional=optional):
                self.choices['optional'] = optional
                self.state.save(self.state.STATE / 'choices.json', self.choices)
                self.config.generate()
                api, web = self.document('api', optional), self.document('web', optional)
                for service in ('tusd', 'minio', 'qdrant'):
                    self.assertFalse(api[service].get('ports'))
                    self.assertIn('devassistant_net', api[service]['networks'])
                self.assertIn('-behind-proxy', api['tusd']['command'])
                # Only the PHP source is mounted: a mount on the parent or on vendor/ hides the image's own copy.
                php_mounts = {v['target']: v['type'] for v in api['python-api']['volumes']
                              if v['target'].startswith('/opt/php-cli')}
                self.assertEqual(php_mounts, {'/opt/php-cli/bin': 'bind', '/opt/php-cli/src': 'bind'})
                self.assertIn('${NEO4J_AUTH%%/*}', api['neo4j']['healthcheck']['test'][1])
                for document in (api, web):
                    for service in document.values():
                        for port in service.get('ports', []):
                            self.assertEqual(port['host_ip'], '127.0.0.1')
                for service in ('web', 'keycloak'):
                    self.assertFalse(web[service].get('ports'))
                if optional:
                    self.assertIn('devassistant_net', web['drawio']['networks'])


if __name__ == '__main__':
    unittest.main()
