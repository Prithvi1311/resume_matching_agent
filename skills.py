"""skills.py - the skill dictionary shared by the job-description parser and the resume parser.

SKILLS   canonical name -> regex alternatives that mean the same thing
IMPLIES  knowing the key implies some knowledge of the values (Spring Boot -> Java)
RELATED  transferable skills: they earn small partial credit and are reported as a gap
"""
from __future__ import annotations

import re

SKILLS: dict[str, str] = {
    "JavaScript": r"javascript|ecmascript|es6", "TypeScript": r"typescript", "React": r"react(?:\.?js)?(?!\s*native)",
    "React Native": r"react\s*native", "Next.js": r"next\.?js", "Vue": r"vue(?:\.?js)?", "Angular": r"angular(?:js)?",
    "Redux": r"redux", "HTML": r"html5?", "CSS": r"css3?|sass|scss", "Tailwind CSS": r"tailwind(?:\s*css)?",
    "Node.js": r"node(?:\.?js)?", "Express": r"express(?:\.?js)", "GraphQL": r"graphql", "REST APIs": r"rest(?:ful)?\s+(?:apis?|services?|web services?)",
    "Java": r"java", "Spring Boot": r"spring\s*boot|spring", "Hibernate": r"hibernate|jpa", "Microservices": r"micro-?services?",
    "Python": r"python", "Django": r"django", "Flask": r"flask", "FastAPI": r"fastapi", "Golang": r"golang", "C++": r"c\+\+", "C#": r"c#|\.net",
    "SQL": r"sql", "PostgreSQL": r"postgres(?:ql)?", "MySQL": r"mysql", "MongoDB": r"mongo(?:db)?", "Redis": r"redis",
    "Kafka": r"(?:apache\s+)?kafka", "RabbitMQ": r"rabbitmq", "Elasticsearch": r"elasticsearch|elk",
    "AWS": r"aws|amazon web services", "GCP": r"gcp|google cloud(?: platform)?", "Azure": r"azure",
    "Docker": r"docker", "Kubernetes": r"kubernetes|k8s", "Terraform": r"terraform", "Ansible": r"ansible", "Jenkins": r"jenkins",
    "GitHub Actions": r"github actions", "CI/CD": r"ci\s*/\s*cd|continuous integration", "Linux": r"linux", "Git": r"git",
    "Prometheus": r"prometheus", "Grafana": r"grafana",
    "Selenium": r"selenium", "Cypress": r"cypress", "Playwright": r"playwright", "Postman": r"postman", "JUnit": r"junit", "PyTest": r"pytest",
    "TestNG": r"testng", "Jest": r"jest", "JMeter": r"jmeter", "Test Automation": r"test automation|automated testing|automation testing|automation frameworks?",
    "Manual Testing": r"manual testing", "API Testing": r"api testing", "Jira": r"jira",
    "Machine Learning": r"machine learning|\bml\b", "Deep Learning": r"deep learning", "PyTorch": r"pytorch", "TensorFlow": r"tensorflow",
    "scikit-learn": r"scikit-?learn|sklearn", "Pandas": r"pandas", "NumPy": r"numpy", "NLP": r"nlp|natural language processing",
    "LLMs": r"llms?|large language models?|generative ai|genai", "RAG": r"rag|retrieval[- ]augmented generation", "LangChain": r"langchain",
    "LangGraph": r"langgraph", "MLOps": r"mlops", "MLflow": r"mlflow", "Computer Vision": r"computer vision|opencv",
    "Spark": r"(?:apache\s+|py)?spark", "Airflow": r"(?:apache\s+)?airflow", "Snowflake": r"snowflake", "dbt": r"dbt", "ETL": r"etl|elt|data pipelines?",
    "Databricks": r"databricks", "Hadoop": r"hadoop", "Data Modeling": r"data model(?:l)?ing", "Tableau": r"tableau", "Power BI": r"power\s*bi",
    "Excel": r"(?:advanced |microsoft )excel", "Statistics": r"statistics|statistical", "Swift": r"swift", "Kotlin": r"kotlin", "Android": r"android", "iOS": r"ios", "Flutter": r"flutter",
}

IMPLIES = {
    "TypeScript": ["JavaScript"], "React": ["JavaScript"], "Vue": ["JavaScript"], "Angular": ["TypeScript", "JavaScript"], "Next.js": ["React", "JavaScript"],
    "Node.js": ["JavaScript"], "Spring Boot": ["Java"], "Hibernate": ["Java"], "Django": ["Python"], "Flask": ["Python"], "FastAPI": ["Python", "REST APIs"],
    "PostgreSQL": ["SQL"], "MySQL": ["SQL"], "Snowflake": ["SQL"], "dbt": ["SQL"], "Kubernetes": ["Docker"], "PyTorch": ["Deep Learning", "Python"],
    "TensorFlow": ["Deep Learning", "Python"], "scikit-learn": ["Machine Learning", "Python"], "Deep Learning": ["Machine Learning"], "Pandas": ["Python"],
    "PyTest": ["Python"], "Selenium": ["Test Automation"], "Cypress": ["Test Automation"], "Playwright": ["Test Automation"], "GitHub Actions": ["CI/CD", "Git"],
    "Jenkins": ["CI/CD"], "Airflow": ["ETL"], "RAG": ["LLMs"], "LangChain": ["LLMs"], "LangGraph": ["LangChain", "LLMs"], "Postman": ["API Testing"],
}

_GROUPS = [
    ["React", "Vue", "Angular"], ["Next.js", "React"], ["AWS", "GCP", "Azure"], ["PostgreSQL", "MySQL"], ["Django", "Flask", "FastAPI"],
    ["Selenium", "Cypress", "Playwright"], ["PyTorch", "TensorFlow"], ["Docker", "Kubernetes"], ["Terraform", "Ansible"], ["Jenkins", "GitHub Actions"],
    ["Kafka", "RabbitMQ"], ["Spark", "Hadoop", "Databricks"], ["Tableau", "Power BI"], ["Prometheus", "Grafana"], ["Swift", "iOS"], ["Kotlin", "Android"],
    ["Java", "Kotlin", "C#"], ["Snowflake", "Databricks"], ["Jest", "Cypress"], ["JUnit", "TestNG", "PyTest"], ["GraphQL", "REST APIs"], ["React Native", "Flutter"],
    ["NLP", "LLMs"], ["Express", "Node.js"], ["MongoDB", "Redis"],
]
RELATED: dict[str, set[str]] = {}
for _g in _GROUPS:
    for _s in _g:
        RELATED.setdefault(_s, set()).update(x for x in _g if x != _s)

_LEFT, _RIGHT = r"(?<![\w+#.\-])", r"(?![\w+#]|\.\w|-\w)"
_COMPILED = {n: re.compile(_LEFT + "(?:" + p + ")" + _RIGHT, re.I) for n, p in SKILLS.items()}
# "Go" is an English word, so only the capitalised word next to a separator counts as the language
_GO = re.compile(r"(?<![\w.])Go(?=\s*(?:,|/|\||;|\)|$|and\b|or\b|developer|engineer|services|microservices))", re.M)


def pattern_for(skill: str) -> re.Pattern:
    """Regex for a skill. Unknown skills fall back to a whole-word match."""
    return _COMPILED.get(skill) or re.compile(_LEFT + re.escape(skill).replace(r"\ ", r"\s+") + _RIGHT, re.I)


def canonical(name: str) -> str:
    """'reactjs' -> 'React', 'k8s' -> 'Kubernetes'. Unknown names are returned trimmed."""
    name = re.sub(r"\s+", " ", name or "").strip(" .,:;")
    if name.lower() in ("go", "go lang"):
        return "Golang"
    for skill in SKILLS:
        if skill.lower() == name.lower():
            return skill
    for skill, rx in _COMPILED.items():
        if rx.fullmatch(name):
            return skill
    return name


def find_spans(text: str) -> list[tuple[int, int, str]]:
    """Every skill mention as (start, end, canonical name), left to right, longest match wins."""
    hits = [(m.start(), m.end(), n) for n, rx in _COMPILED.items() for m in rx.finditer(text)]
    hits += [(m.start(), m.end(), "Golang") for m in _GO.finditer(text)]
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    out: list[tuple[int, int, str]] = []
    for h in hits:
        if not out or h[0] >= out[-1][1]:
            out.append(h)
    return out


def find_skills(text: str) -> list[str]:
    return list(dict.fromkeys(name for _, _, name in find_spans(text)))
