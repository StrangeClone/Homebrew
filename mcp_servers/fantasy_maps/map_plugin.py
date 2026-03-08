from numpy import ndarray
from abc import abstractmethod

class MapPlugin:

    def __init__(self, name : str):
        self.__name = name

    @property
    def name(self):
        return self.__name

    @abstractmethod
    def feature_map(self, points : ndarray, heights_map : ndarray, dimensions: tuple[int, int]) -> ndarray:
        pass
    
    @abstractmethod
    def save(self, directory):
        pass

    @abstractmethod
    def load(self, directory, **kwargs):
        pass