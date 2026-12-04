from setuptools import setup

try:
    # Compiles translations; the distutils.commands entry point is not visible in isolated builds.
    from pretix_plugin_build.build import CustomBuild

    cmdclass = {"build": CustomBuild}
except ImportError:  # pragma: no cover
    cmdclass = {}

setup(cmdclass=cmdclass)
