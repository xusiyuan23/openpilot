import pyray as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.label import gui_label
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.widget import Widget
from openpilot.bluepilot.ui.lib.i18n import tr


class PrimeWidget(Widget):
  """Widget for displaying comma prime subscription status"""

  PRIME_BG_COLOR = rl.Color(51, 51, 51, 255)

  def _render(self, rect):
    if ui_state.prime_state.is_prime():
      self._render_for_prime_user(rect)
    else:
      self._render_for_non_prime_users(rect)

  def _render_for_non_prime_users(self, rect: rl.Rectangle):
    """Renders the advertisement for non-Prime users."""

    rl.draw_rectangle_rounded(rect, 0.02, 10, self.PRIME_BG_COLOR)

    # Layout (compact so it also fits below the home trip statistics card)
    x, y = rect.x + 64, rect.y + 44
    w = rect.width - 128

    # Title
    gui_label(rl.Rectangle(x, y, w, 76), tr("Upgrade Now"), 64, font_weight=FontWeight.BOLD)

    # Description with wrapping
    desc_y = y + 86
    font = gui_app.font(FontWeight.LIGHT)
    desc = tr("Become a comma prime member at connect.comma.ai")
    wrapped_text = "\n".join(wrap_text(font, desc, 46, int(w)))
    text_size = measure_text_cached(font, wrapped_text, 46)
    rl.draw_text_ex(font, wrapped_text, rl.Vector2(x, desc_y), 46, 0, rl.Color(255, 255, 255, 255))

    # Features section
    features_y = desc_y + text_size.y + 28
    gui_label(rl.Rectangle(x, features_y, w, 44), tr("PRIME FEATURES:"), 36, font_weight=FontWeight.BOLD)

    # Feature list
    features = [
      tr("Remote access"),
      tr("24/7 LTE connectivity"),
      tr("1 year of drive storage"),
      tr("Remote snapshots"),
    ]
    for i, feature in enumerate(features):
      item_y = features_y + 56 + i * 54
      if item_y + 46 > rect.y + rect.height:
        break
      gui_label(rl.Rectangle(x, item_y, 44, 48), "✓", 42, color=rl.Color(70, 91, 234, 255))
      gui_label(rl.Rectangle(x + 54, item_y, w - 54, 48), feature, 42)

  def _render_for_prime_user(self, rect: rl.Rectangle):
    """Renders the prime user widget with subscription status."""

    rl.draw_rectangle_rounded(rl.Rectangle(rect.x, rect.y, rect.width, 230), 0.02, 10, self.PRIME_BG_COLOR)

    x = rect.x + 56
    y = rect.y + 40

    font = gui_app.font(FontWeight.BOLD)
    rl.draw_text_ex(font, f"✓ {tr('SUBSCRIBED')}", rl.Vector2(x, y), 41, 0, rl.Color(134, 255, 78, 255))
    rl.draw_text_ex(font, "comma prime", rl.Vector2(x, y + 61), 75, 0, rl.WHITE)
