from dto.feed_dto import FeedDTO
from dto.entry_dto import EntryDTO
from gui.embed_custom import EmbedCustom
from utils.text_processor import TextProcessor

class EmbedFeed(EmbedCustom):
    def __init__(self, id_server: str, feed_dto: FeedDTO, entry_dto: EntryDTO, **kwargs):
        # Khởi tạo các thuộc tính
        self.__feed = feed_dto
        self.__entry = entry_dto
        
        self.__link = self.__feed.get_link_feed()
        self.__logo = self.__feed.get_logo_feed()
        self.__footer_text = self.__feed.get_description_feed()
        self.__title = self.__feed.get_title_feed()
        self.__image = ""  # Khởi tạo mặc định cho __image nếu không có ảnh

        # Gọi super để kế thừa khởi tạo từ lớp cha CustomEmbed
        super().__init__(id_server=id_server, description="", **kwargs)

        # Ghép description thô
        raw_description = f"""
            [**Xem bài viết**]({self.__entry.get_link_entry()})
            {self.__entry.get_description_entry()}
        """
        raw_description = TextProcessor.clean_feed_text(raw_description)

        # Giới hạn 2000 ký tự
        if len(raw_description) > 2000:
            self.description = raw_description[:2000] + "\n(Còn tiếp)"
        else:
            self.description = raw_description

        # Kiểm tra nếu có image từ entry
        if self.__entry is not None and self.__entry.get_image_entry() != "":
            self.__image = self.__entry.get_image_entry()
            self.set_image(url=self.__image)  # Cài đặt ảnh cho embed nếu có

        # Cài đặt các thông tin của Embed như author và footer
        self.set_author(name=self.__title, url=self.__link, icon_url=self.__logo)
        self.set_footer(text=self.__footer_text)
