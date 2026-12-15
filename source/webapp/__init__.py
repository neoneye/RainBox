"""rainbox web application.

`core` builds the Flask `app` and the Flask-Admin views. The view modules
register their routes against that shared `app` on import, so importing them
here (after core) is what wires up the URL map. `app` is re-exported so
`from webapp import app` keeps working for core.py.
"""

from .core import app  # noqa: F401  (creates the app + admin)

# Importing these registers their @app.route handlers. Order is irrelevant
# between them; each only depends on .core, which is already imported above.
from . import pages  # noqa: F401,E402
from . import models_views  # noqa: F401,E402
from . import model_group_views  # noqa: F401,E402
from . import benchmark_views  # noqa: F401,E402
from . import benchmark_editdocument_views  # noqa: F401,E402
from . import benchmark_kanban_views  # noqa: F401,E402
from . import benchmark_mcp_views  # noqa: F401,E402
from . import benchmark_story_views  # noqa: F401,E402
from . import benchmark_vision_views  # noqa: F401,E402
from . import agent_views  # noqa: F401,E402
from . import chat_views  # noqa: F401,E402
from . import chat_api  # noqa: F401,E402
from . import chat_continue  # noqa: F401,E402
from . import tts_kokoro_views  # noqa: F401,E402
from . import tts_lfm3_views  # noqa: F401,E402
from . import tts_dotstts_views  # noqa: F401,E402
from . import stt_whisper_views  # noqa: F401,E402
from . import stt_gemma4_views  # noqa: F401,E402
from . import stt_lfm3_views  # noqa: F401,E402
from . import voice_echo_views  # noqa: F401,E402
from . import multimodal_demo_views  # noqa: F401,E402
from . import cron_views  # noqa: F401,E402
from . import cron_api  # noqa: F401,E402
from . import doctor_views  # noqa: F401,E402
from . import kanban_views  # noqa: F401,E402
from . import kanban_api  # noqa: F401,E402
from . import git_views  # noqa: F401,E402
from . import git_api  # noqa: F401,E402
from . import commander_views  # noqa: F401,E402
from . import commander_api  # noqa: F401,E402
from . import prompt_views  # noqa: F401,E402
from . import prompt_api  # noqa: F401,E402
from . import profile_views  # noqa: F401,E402
from . import profile_api  # noqa: F401,E402
from . import persona_api  # noqa: F401,E402
from . import persona_views  # noqa: F401,E402
from . import config_views  # noqa: F401,E402
from . import services_api  # noqa: F401,E402
from . import bridges_api  # noqa: F401,E402
from . import bridges_views  # noqa: F401,E402
from . import memory_views  # noqa: F401,E402
from . import memory_api  # noqa: F401,E402
from . import memory_developer_views  # noqa: F401,E402
from . import assistant_views  # noqa: F401,E402
from . import assistant_overview_api  # noqa: F401,E402
from . import assistant_overview_views  # noqa: F401,E402
from . import second_opinion_views  # noqa: F401,E402
from . import housekeeping_views  # noqa: F401,E402
from . import user_views  # noqa: F401,E402
from . import find_views  # noqa: F401,E402
from . import qa_entry_views  # noqa: F401,E402
from . import activity_views  # noqa: F401,E402
from . import diary_views  # noqa: F401,E402

__all__ = ["app"]
