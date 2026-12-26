"""kastel : sauvegarde et restauration de machines virtuelles vSphere (contrôleur, API, interface)."""
import os

_v = os.path.join(os.path.dirname(__file__), 'VERSION')
__version__ = open(_v).read().strip() if os.path.exists(_v) else '0.3.1'
