import json
import io

ROOT_NAME = 'ROOT'

class BodyPartTemplate:

    def __init__(self):
        self._children = list()

    def extract_data(parent, json_data : dict):
        new_part = BodyPartTemplate()

        new_part._parent = parent
        parent._children.append(new_part)

        new_part._name = json_data['name']
        new_part._base_HP = json_data['base_HP']

        new_part._contributions = dict()
        if 'contributions' in json_data:
            for contribution in json_data['contributions'].items():
                new_part._contributions[contribution[0]] = contribution[1]
        
        new_part._parent_coverage = json_data['parent_coverage']
        if 'coverage' in json_data :
            new_part._coverage = json_data['coverage']
        else:
            new_part._coverage = 0

        if 'children' in json_data :
            for child in json_data['children'] : BodyPartTemplate.extract_data(new_part, child)

        return new_part

    def load(json_file : str):
        data = json.load(io.open(json_file))

        root = BodyPartTemplate()
        root._name = ROOT_NAME
        for child in data['children'] : BodyPartTemplate.extract_data(root, child)
        return root

    @property
    def name(self) -> str:
        return self._name

    @property
    def max_HP(self) -> float:
        return self._max_HP

    @property
    def contributions(self) -> dict[str, float]:
        return self._contributions

    @property
    def parent_coverage(self) -> float:
        return self._parent_coverage

    @property
    def coverage(self) -> float:
        return self._coverage

    @property
    def children(self) -> list:
        return self._children

    @property
    def parent(self):
        return self._parent

    @property
    def is_root(self) -> bool:
        return self.parent is not None

    def __str__(self) -> str:
        return self._name

class BodyPartInstance:

    def __init__(self, template : BodyPartTemplate, quality : float):
        self._template = template
        self._quality = quality
        self._current_HP = self.max_HP
        self._destroyed = False

        self._children = []
        for child in self.template.children:
            self._children.append(BodyPartTemplate(child, 1))

    @property
    def template(self) -> BodyPartTemplate:
        return self._template

    @property
    def quality(self) -> float:
        return self._quality

    @property
    def max_HP(self) -> float:
        return self.quality * self.template.max_HP

    @property
    def current_HP(self) -> float:
        return self._current_HP

    @current_HP.setter
    def current_HP(self, a : float):
        self._current_HP = max(min(a, self.max_HP), 0)
        if self.current_HP == 0:
            self.destroy()

    def destroy(self):
        self._destroyed = True
        for child in self.children:
            child.destroy()

    @property
    def is_destroyed(self) -> bool:
        return self._destroyed

    @property
    def children(self) -> list:
        return self._children

    @property
    def contributions(self, ability : str) -> float:
        return (self.template.contributions[ability] if ability in self.template.contributions else 0) * (self.current_HP / self.max_HP) * self.quality