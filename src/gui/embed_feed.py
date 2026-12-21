from dto.feed_dto import FeedDTO
from dto.entry_dto import EntryDTO
from gui.embed_custom import EmbedCustom
from utils.text_processor import TextProcessor
from utils.url_safety import safe_http_url

class EmbedFeed(EmbedCustom):
    def __init__(self, id_server: str, feed_dto: FeedDTO, entry_dto: EntryDTO, **kwargs):
        # Khởi tạo các thuộc tính
        self.__feed = feed_dto
        self.__entry = entry_dto
        
        # Rows stored before URL filtering existed may still hold non-http values.
        self.__link = safe_http_url(self.__feed.get_link_feed()) or None
        self.__logo = safe_http_url(self.__feed.get_logo_feed()) or None
        entry_link = safe_http_url(self.__entry.get_link_entry())
        self.__footer_text = self.__feed.get_description_feed()
        self.__title = self.__feed.get_title_feed()
        self.__image = ""  # Khởi tạo mặc định cho __image nếu không có ảnh

        # Gọi super để kế thừa khởi tạo từ lớp cha CustomEmbed
        super().__init__(id_server=id_server, description="", **kwargs)

        # Ghép description thô
        read_more = f"[**Xem bài viết**]({entry_link})" if entry_link else ""
        raw_description = f"""
            {read_more}
            {self.__entry.get_description_entry()}
        """
        raw_description = TextProcessor.clean_feed_text(raw_description)

        # Giới hạn 2000 ký tự
        if len(raw_description) > 2000:
            self.description = raw_description[:2000] + "\n(Còn tiếp)"
        else:
            self.description = raw_description

        # Kiểm tra nếu có image từ entry
        image = safe_http_url(self.__entry.get_image_entry()) if self.__entry is not None else ""
        if image:
            self.__image = image
            self.set_image(url=self.__image)  # Cài đặt ảnh cho embed nếu có

        # Cài đặt các thông tin của Embed như author và footer
        self.set_author(name=self.__title, url=self.__link, icon_url=self.__logo)
        self.set_footer(text=self.__footer_text)
