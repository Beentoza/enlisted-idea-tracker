from struct import unpack_from

from sqlalchemy import LargeBinary, TypeDecorator


class PackedEmbedding(TypeDecorator):
    impl = LargeBinary
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None:
            return None

        import numpy as np

        scale = np.float32(unpack_from("!f", value)[0])
        coordinates = np.frombuffer(value, dtype=np.int8, offset=4)
        return coordinates.astype(np.float32) * scale
