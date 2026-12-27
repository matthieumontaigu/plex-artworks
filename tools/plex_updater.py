import logging
import re
from urllib.parse import SplitResult, parse_qs, urlsplit

from client.apple_tv.extract import get_apple_tv_artworks
from client.plex.manager import PlexManager

logger = logging.getLogger(__name__)


def _split_service_url(url: str, domain: str) -> SplitResult:
    error_message = f"Expected an HTTPS URL string on {domain}."
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ValueError(error_message)

    try:
        parts = urlsplit(url)
    except ValueError as error:
        raise ValueError(error_message) from error

    if parts.scheme != "https" or parts.netloc.lower() != domain:
        raise ValueError(error_message)
    return parts


class PlexUpdater:
    def __init__(self, plex_manager: PlexManager) -> None:
        self.plex_manager = plex_manager

    def update(
        self,
        plex_url: str,
        apple_tv_url: str,
        *,
        poster: bool = True,
        background: bool = True,
        logo: bool = True,
    ) -> None:
        id = self.get_plex_id(plex_url)
        apple_tv_url = self.parse_apple_tv_url(apple_tv_url)
        _, poster_url, background_url, logo_url = get_apple_tv_artworks(apple_tv_url)
        if poster:
            self.upload_image(id, "poster", poster_url)
        if background:
            self.upload_image(id, "background", background_url)
        if logo:
            self.upload_image(id, "logo", logo_url)

    def upload_image(self, id: int, image_type: str, image_url: str | None) -> None:
        if image_url is None:
            logger.warning(f"No {image_type} found in Apple TV.")
            return None
        self.plex_manager.upload_image(id, image_type, image_url)
        logger.info(f"Uploaded {image_type} from Apple TV for ID {id}.")

    def upload_logo_from_url(self, plex_url: str, logo_url: str) -> None:
        id = self.get_plex_id(plex_url)
        self.plex_manager.upload_logo(id, logo_url)

    @staticmethod
    def parse_apple_tv_url(url: str) -> str:
        """Validate an Apple TV URL and handle duplicate Safari shares.

        Apple Shortcuts can receive an Apple TV URL shared from Safari twice
        in one string, separated by a newline. Keep the first copy. Shares
        from the Apple TV app arrive as a single URL.
        """
        if isinstance(url, str):
            first_url, newline, second_url = url.partition("\n")
            if newline and first_url == second_url:
                url = first_url

        _split_service_url(url, "tv.apple.com")
        return url

    @staticmethod
    def get_plex_id(url: str) -> int:
        parts = _split_service_url(url, "app.plex.tv")
        route, _, query = parts.fragment.partition("?")
        if parts.path not in {"/desktop", "/desktop/"} or not re.fullmatch(
            r"!/server/[^/#]+/details", route
        ):
            raise ValueError("Plex URL must point to a Plex web item details page.")

        keys = parse_qs(query, keep_blank_values=True).get("key", [])
        if len(keys) == 1:
            match = re.fullmatch(r"/library/metadata/([0-9]+)", keys[0])
            if match:
                return int(match.group(1))
        raise ValueError("Plex URL must contain one /library/metadata/<numeric ID> key.")


if __name__ == "__main__":
    import argparse

    from utils.file_utils import load_json_file
    from utils.logger import setup_logging

    setup_logging()

    parser = argparse.ArgumentParser(description="Update Plex item images.")

    subparsers = parser.add_subparsers(dest="command", required=True, help="Commands")

    # Apple subparser
    apple_parser = subparsers.add_parser(
        "apple", help="Update Plex item images from Apple TV"
    )
    apple_parser.add_argument(
        "--config-path", type=str, required=True, help="Path to config file"
    )
    apple_parser.add_argument(
        "--plex-url", type=str, required=True, help="Plex item URL"
    )
    apple_parser.add_argument(
        "--apple-url", type=str, required=True, help="Apple TV item URL"
    )

    # Logo subparser
    logo_parser = subparsers.add_parser(
        "logo", help="Upload logo from URL to Plex item"
    )
    logo_parser.add_argument(
        "--config-path", type=str, required=True, help="Path to config file"
    )
    logo_parser.add_argument(
        "--plex-url", type=str, required=True, help="Plex item URL"
    )
    logo_parser.add_argument(
        "--logo-url", type=str, required=True, help="Logo image URL"
    )

    args = parser.parse_args()
    try:
        PlexUpdater.get_plex_id(args.plex_url)
    except ValueError as error:
        parser.error(str(error))

    if args.command == "apple":
        try:
            args.apple_url = PlexUpdater.parse_apple_tv_url(args.apple_url)
        except ValueError as error:
            parser.error(f"{error}\nReceived --apple-url: {args.apple_url!a}")

    config = load_json_file(args.config_path)
    plex_manager = PlexManager(**config["plex"])
    plex_updater = PlexUpdater(plex_manager)

    if args.command == "apple":
        plex_updater.update(args.plex_url, args.apple_url)
    elif args.command == "logo":
        plex_updater.upload_logo_from_url(args.plex_url, args.logo_url)
