"""Link recognition and YouTube title parsing (offline)."""

import unittest

from mixkeep import sources, ytplaylist
from mixkeep.models import SourceError


class ParseUrlTest(unittest.TestCase):
    def test_links(self):
        cases = {
            "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc": ("spotify", "playlist", "37i9dQZF1DXcBWIGoYBM5M"),
            "https://open.spotify.com/intl-de/album/4m2880jivSbbyEGAKfITCa": ("spotify", "album", "4m2880jivSbbyEGAKfITCa"),
            "https://music.apple.com/us/playlist/todays-hits/pl.f4d106fed2bd41149aaacabb233eb5eb": ("apple", "playlist", "pl.f4d106fed2bd41149aaacabb233eb5eb"),
            "https://music.apple.com/gb/playlist/pl.u-AkAmPlyUxM1zPv": ("apple", "playlist", "pl.u-AkAmPlyUxM1zPv"),
            "https://music.apple.com/us/album/random-access-memories/617154241": ("apple", "album", "617154241"),
            "https://music.apple.com/us/album/get-lucky/617154241?i=617154366": ("apple", "song", "617154366"),
            "https://music.apple.com/us/song/get-lucky/617154366": ("apple", "song", "617154366"),
            "https://www.youtube.com/playlist?list=PLFgquLnL59alCl_2TQvOiD5Vgm1hCaGSI": ("youtube", "playlist", "PLFgquLnL59alCl_2TQvOiD5Vgm1hCaGSI"),
            "https://music.youtube.com/playlist?list=OLAK5uy_kVZXkx0iK0V8aLy2uBPVzdHLZ9sP2KJr4": ("youtube", "playlist", "OLAK5uy_kVZXkx0iK0V8aLy2uBPVzdHLZ9sP2KJr4"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLFgquLnL59alCl_2TQvOiD5Vgm1hCaGSI": ("youtube", "playlist", "PLFgquLnL59alCl_2TQvOiD5Vgm1hCaGSI"),
            # A Mix (made up for each viewer, unreadable): download the song that was playing.
            "https://www.youtube.com/watch?v=FolGD3-Ghal&list=RDFolGD3-Ghal&start_radio=1": ("youtube", "video", "FolGD3-Ghal"),
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=WL&index=3": ("youtube", "video", "dQw4w9WgXcQ"),
            "https://music.youtube.com/playlist?list=RDCLAK5uy_kmPRjHDECIcuVwnKsx2Ng7fyNgFKWNJFs": ("youtube", "playlist", "RDCLAK5uy_kmPRjHDECIcuVwnKsx2Ng7fyNgFKWNJFs"),
            "https://youtu.be/dQw4w9WgXcQ?si=x": ("youtube", "video", "dQw4w9WgXcQ"),
            "https://music.youtube.com/watch?v=dQw4w9WgXcQ": ("youtube", "video", "dQw4w9WgXcQ"),
        }
        for url, want in cases.items():
            with self.subTest(url=url):
                self.assertEqual(sources.parse_url(url), want)

    def test_rejects_other_links(self):
        for url in ("https://example.com/playlist?list=PLFgquLnL59alCl", "not a link",
                    "https://www.youtube.com/@somechannel", "https://music.apple.com/us/artist/x/123"):
            with self.subTest(url=url), self.assertRaises(SourceError):
                sources.parse_url(url)


class SplitTitleTest(unittest.TestCase):
    def test_titles(self):
        cases = [
            # (video title, channel) -> (artist, title)
            (("Arcángel - FN8 ( Video Lyric )", "Arcangel"), ("Arcángel", "FN8")),
            (("BELLAKEO (Video Oficial) - Peso Pluma, Anitta", "Peso Pluma"), ("Peso Pluma, Anitta", "BELLAKEO")),
            (("Real Boston Richey - The Type (Official Music Video) ft. YTB Fatt", "Real Boston Richey"),
             ("Real Boston Richey", "The Type ft. YTB Fatt")),
            (("La Diabla", "Xavi Oficial"), ("Xavi", "La Diabla")),
            (("Go Easy", "Dua Lipa - Topic"), ("Dua Lipa", "Go Easy")),
            (("Rick Astley - Never Gonna Give You Up (Official Music Video)", "Rick Astley"),
             ("Rick Astley", "Never Gonna Give You Up")),
            (("Daft Punk - Get Lucky (Official Audio) ft. Pharrell Williams, Nile Rodgers", "DaftPunkVEVO"),
             ("Daft Punk", "Get Lucky ft. Pharrell Williams, Nile Rodgers")),
            (("Bohemian Rhapsody (Remastered 2011)", "Queen Official"), ("Queen", "Bohemian Rhapsody (Remastered 2011)")),
            (("Taylor Swift - Anti-Hero (Official Music Video)", "TaylorSwiftVEVO"), ("Taylor Swift", "Anti-Hero")),
            (("Drake – You Broke My Heart", "Drake"), ("Drake", "You Broke My Heart")),
            (("BENDECIDOS - VIDEO OFICIAL", "SANTA SUERTE MUSIC"), ("SANTA SUERTE", "BENDECIDOS")),
            (("Kany García, Carin Leon - Te Lo Agradezco (Letra/Lyrics)", "Caguama"),
             ("Kany García, Carin Leon", "Te Lo Agradezco")),
            (("BAD BUNNY - NO ME QUIERO CASAR (Official Video) | nadie sabe lo que va a pasar mañana", "Bad Bunny"),
             ("BAD BUNNY", "NO ME QUIERO CASAR")),
            (('ITZY "BORN TO BE" M/V @ITZY', "JYP Entertainment"), ("ITZY", "BORN TO BE")),
            (("지민 (Jimin) 'Closer Than This' Official MV", "HYBE LABELS"), ("지민 (Jimin)", "Closer Than This")),
            (("정국 (Jung Kook), USHER ‘Standing Next to You - USHER Remix’ Official Performance Video", "BANGTANTV"),
             ("정국 (Jung Kook), USHER", "Standing Next to You - USHER Remix")),
            (("El Alfa “El Jefe” X Donaty X Fuerza Regida - TORETTO", "ElAlfaElJefeTV"),
             ("El Alfa “El Jefe” X Donaty X Fuerza Regida", "TORETTO")),
            (("NLE Choppa - Shotta Flow 7 “FINAL” (Official Music Video)", "NLE CHOPPA"),
             ("NLE Choppa", "Shotta Flow 7 “FINAL”")),
        ]
        for (title, channel), want in cases:
            with self.subTest(title=title):
                self.assertEqual(ytplaylist.split_title(title, channel), want)


if __name__ == "__main__":
    unittest.main()
