"""Infer a shared collection directory using the reusable Jinja output analysis."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable, Mapping

from jinja2 import Environment, TemplateError, nodes

from jinja_analysis import UnknownOutput, analyze_template, expression_dependencies
from jinja_analysis.expressions import analysis_environment

from backend.utils.name_length import fit_name
from backend.utils.output_template import TemplateFieldScope, output_template_fields_about

_ITEM_MARK, _COLLECTION_START, _COLLECTION_END = "\x01", "\x02", "\x03"
_SEASON_FOLDER = re.compile(r"^(?:s(?:eason)?[\W_]?\d+|specials|extras|trailers|featurettes)$", re.I)
_COLLECTION_VALUE = re.compile("\x02(.*?)\x03", re.S)


@dataclass(frozen=True)
class CollectionMediaDirectory:
    path: str | None
    reason: str | None = None


def _emitted_outputs(node: nodes.Node):
    if isinstance(node, (nodes.Macro, nodes.Assign, nodes.AssignBlock)):
        return
    if isinstance(node, nodes.Output):
        yield node
    for child in node.iter_child_nodes():
        yield from _emitted_outputs(child)


def _trim_straight_line_filename(tree: nodes.Template) -> None:
    """Filename-only logic cannot affect a directory; trim only a proven boundary."""
    last = None
    for output in _emitted_outputs(tree):
        for index, expression in enumerate(output.nodes):
            if isinstance(expression, nodes.TemplateData) and "/" in expression.data:
                last = (output, index, expression.data.rfind("/") + 1)
    if last is None:
        return
    output, index, offset = last
    body_index = next((i for i, statement in enumerate(tree.body) if statement is output), None)
    if body_index is None:
        return
    output.nodes = [*output.nodes[:index], nodes.TemplateData(output.nodes[index].data[:offset])]
    tree.body = tree.body[:body_index + 1]


def _valueless_collection_shares(root: list[str], valueless_candidates: Callable[[], tuple[list, str | None]]) -> bool:
    """Whether a collection without any values of its own would be placed in ``root`` too.

    A folder named by a collection value only belongs to that collection when the value is there: a template's
    fallback for an empty value, such as ``collection_author or 'NA'``, is one folder every such collection shares.
    """
    try:
        blank, _ = valueless_candidates()
    except (TemplateError, TypeError, ValueError, ArithmeticError):
        return False
    return any(parts[:len(root)] == root for parts, _ in blank)


def infer_collection_media_directory(
    output_template: str,
    values: Mapping[str, object],
    *,
    environment: Environment,
    sanitize_component: Callable[[str], str],
    season_names: tuple[str, ...] = (),
) -> CollectionMediaDirectory:
    """Apply collection/season directory policy to guarded symbolic Jinja output.

    Real collection values are known constants; episode/season values remain symbolic.
    Markers are added only after Jinja evaluates expressions, never to filters'
    inputs. An incomplete analysis can still yield a proven directory prefix.
    """
    try:
        if any(marker in output_template for marker in (_ITEM_MARK, _COLLECTION_START, _COLLECTION_END)):
            raise ValueError("Output template contains unsupported control characters.")
        tree = environment.parse(output_template)
        if any(tree.find_all((nodes.Include, nodes.Import, nodes.FromImport, nodes.Extends))):
            raise ValueError("Collection root cannot be inferred from an external template.")
        _trim_straight_line_filename(tree)
        # The values about the collection, such as its author and creator, are the same for each of its episodes,
        # so a folder named by them is the collection's own or above it.
        about_collection = output_template_fields_about(TemplateFieldScope.COLLECTION)
        collection_fields = {
            name for name in values if name in about_collection or name.startswith("meta_collection_")
        }
        known_seasons = {sanitize_component(name).casefold() for name in season_names if name}
        collection_names = {sanitize_component(str(values[name])) for name in ("collection", "collection_title") if values.get(name)}

        def candidates_for(known: Mapping[str, object]) -> tuple[list[tuple[list[str], list[bool]]], str | None]:
            analysis = analyze_template(tree, environment=environment, variables=values, known_values=known)
            evaluator = analysis_environment(environment)
            found = []
            for variant in analysis.variants:
                output = []
                for part in variant.parts:
                    if isinstance(part, str):
                        output.append(part)
                    elif isinstance(part, UnknownOutput):
                        output.append(_ITEM_MARK)
                    else:
                        dependencies = expression_dependencies(part)
                        if dependencies - collection_fields:
                            output.append(_ITEM_MARK)
                            continue
                        ast = nodes.Template([nodes.Output([part])]).set_lineno(1).set_environment(evaluator)
                        value = evaluator.from_string(ast).render()
                        output.append(_COLLECTION_START + value + _COLLECTION_END if dependencies & collection_fields else value)
                rendered = "".join(output)
                if not rendered.startswith("/downloads/") or "\n" in rendered or "\r" in rendered:
                    raise ValueError("Every output branch must stay inside /downloads/ on a single line.")
                if len(rendered) > 8192:
                    raise ValueError("Rendered output path is too long.")
                parts, identities = [], []
                for component in rendered.split("/")[2:-1]:
                    if _ITEM_MARK in component:
                        break
                    collection_value = any(_COLLECTION_VALUE.findall(component))
                    plain = component.replace(_COLLECTION_START, "").replace(_COLLECTION_END, "")
                    if not plain:
                        continue
                    if plain in {".", ".."}:
                        raise ValueError("Collection root cannot contain relative path components.")
                    # Shortened as a download's folders are, when its name is too long for the filesystem.
                    cleaned = fit_name(sanitize_component(plain))
                    if any(identities) and not collection_value and (
                        _SEASON_FOLDER.fullmatch(cleaned) or cleaned.casefold() in known_seasons
                    ):
                        break
                    parts.append(cleaned)
                    identities.append(collection_value or cleaned in collection_names)
                found.append((parts, identities))
            return found, analysis.reason

        candidates, reason = candidates_for({name: values[name] for name in collection_fields})
        if not candidates:
            raise ValueError(reason or "No reachable output path could be established.")
        common = candidates[0][0].copy()
        for parts, _ in candidates[1:]:
            shared_length = 0
            for left, right in zip(common, parts):
                if left != right:
                    break
                shared_length += 1
            common = common[:shared_length]
        if not common or not all(any(identities[:len(common)]) for _, identities in candidates) or (
            not collection_names.intersection(common) and _valueless_collection_shares(
            common, lambda: candidates_for(dict.fromkeys(collection_fields, "")),
        )
        ):
            raise ValueError("No shared collection-specific directory could be established. Artwork will not be written to a shared library folder.")
        return CollectionMediaDirectory("/downloads/" + "/".join(common))
    except (TemplateError, TypeError, ValueError, ArithmeticError) as exc:
        return CollectionMediaDirectory(None, str(exc))
