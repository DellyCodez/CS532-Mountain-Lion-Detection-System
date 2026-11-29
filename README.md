# CS 532 - Mountain Lion Detection System

This repository is for our CS 532 Software Engineering team project.

The Mountain Lion Detection System is being designed to help California State Park rangers monitor possible mountain lion activity. The system will receive detection alerts, allow rangers to classify alerts, and provide reports based on the recorded activity.

## Project Documents

Project documentation is organized under the `docs` folder:

- `requirements` - project requirements
- `configuration` - configuration and version control plans
- `design` - system and interface design documents
- `testing` - test plans and test results
- `sdf` - Software Development Folder information

## Version Control

- `main` is the current approved version of the project.
- `development` is used for team development and integration.
- Separate task branches should be used for individual features, fixes, or documentation changes.
- Pull requests should be used before changes are added to the shared project branches.

More information is available in `docs/configuration/VERSION_CONTROL_PLAN.md`.

## Environment Setup

The Mountain Lion Detection System can run on any computer with Python, Git, FFmpeg, and the required Python packages installed. The project does not depend on hardcoded paths from the original development computer.

### Required Software

- Python 3.11 or newer
- Git
- FFmpeg
- BirdNET Analyzer

#### macOS

```bash
brew install python git ffmpeg
