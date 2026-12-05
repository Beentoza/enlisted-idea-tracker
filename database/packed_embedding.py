from struct import pack, unpack_from

from sqlalchemy import LargeBinary, TypeDecorator


class PackedEmbedding(TypeDecorator):
    impl = LargeBinary
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None

        import numpy as np

        vector = np.asarray(value, dtype=np.float32)
        if vector.ndim != 1 or not np.isfinite(vector).all():
            raise ValueError("Expected a finite one-dimensional embedding")
        scale = np.max(np.abs(vector), initial=np.float32(0)) / np.float32(127)
        if scale == 0:
            return pack("!f", scale) + bytes(vector.size)
        coordinates = np.clip(np.rint(vector / scale), -127, 127).astype(np.int8)
        return pack("!f", scale) + coordinates.tobytes()

    def process_result_value(self, value, dialect):
        if value is None:
            return None

        import numpy as np

        scale = np.float32(unpack_from("!f", value)[0])
        coordinates = np.frombuffer(value, dtype=np.int8, offset=4)
        return coordinates.astype(np.float32) * scale
