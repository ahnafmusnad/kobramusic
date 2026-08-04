"""Radio mode: keep the music playing with related YouTube Music tracks.

Radio turns the player into a hands-free jukebox.  When the queue runs out
(and repeat is off) the engine asks the :class:`RadioService` to expand the
last track into a fresh set of similar songs, exactly like YouTube Music's
auto-play.  The same service powers "Start radio" from any selected track.
"""

from kobramusic.radio.service import RadioService

__all__ = ["RadioService"]
