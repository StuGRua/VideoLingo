from pathlib import Path

from setuptools import setup, find_packages

NAME = 'VideoLingo'
VERSION = '3.0.3'

ROOT = Path(__file__).resolve().parent

with (ROOT / 'requirements.txt').open(encoding='utf-8') as f:
    requirements = f.read().splitlines()

setup(
    name=NAME,
    version=VERSION,
    packages=find_packages(exclude=['tests', 'tests.*']),
    install_requires=requirements,
    entry_points={'console_scripts': ['videolingo=videolingo_cli.cli:main']},
)
