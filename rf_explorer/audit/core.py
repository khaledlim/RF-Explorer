
class Collector:
    def __init__(self, scanners):
        self.scanners = scanners

    def run(self, path, result):
        for scanner in self.scanners:
            scanner.scan(path, result)

class AuditResult:
    def __init__(self):
        self.files = []
        self.summary = {
            "suites": 0,
            "tests": 0,
            "keywords": 0,
            "technical_keywords": 0,
            "variables": 0
        }
        self.tags = {}
        self.tag_tests = {}
        self.libraries = []  
        self.resources = []  
        self.libraries_set = set()  
        self.resources_set = set()  
        self.settings_usage = {"libraries": {}, "resources": {}}
        self.keyword_groups = {}
        self.keyword_catalog = {}
        self.library_catalog_loaded = set()
        self.keyword_sources = {}
        self.keyword_locations = {}
        self.library_locations = {}
        self.resource_imports = {}
        self.technical_scanned = False
        self.imported_catalogs = set()
        self.executions = []
        self.execution_runs = []
        self.artifacts = []

class Issue:
    def __init__(self, severity, rule, message, file):
        self.severity = severity
        self.rule = rule
        self.message = message
        self.file = file
