"""Shared inventory sorting and image identity regression coverage."""

import unittest

from PySide6.QtCore import Qt, QPersistentModelIndex
from PySide6.QtWidgets import QApplication, QTableView

from kim_collection_ui import TableModel, InventoryProxy
from kim_journey_dialog import JourneyInventoryModel


class InventorySortingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.rows = [
            ("B.jpg", "CameraA", "", "/images/4.jpg"),
            ("a.jpg", "CameraB", "2026-12-02", "/images/3.jpg"),
            ("A.jpg", "CameraA", "2026-12-01", "/images/2.jpg"),
            ("c.jpg", "", "2026-12-03", "/images/1.jpg"),
            ("", "CameraB", "", "/images/5.jpg"),
        ]

    @staticmethod
    def expected(rows, column, order, query=""):
        terms = query.casefold().split()
        return sorted(
            [
                row for row in rows
                if all(
                    term in " ".join(map(str, row)).casefold()
                    for term in terms
                )
            ],
            key=lambda row: (
                not bool(row[column]),
                str(row[column]).casefold(),
                str(row[-1]).casefold(),
            ),
            reverse=order == Qt.DescendingOrder,
        )

    @staticmethod
    def visible(model, proxy):
        return [
            model.rows[proxy.mapToSource(proxy.index(i, 0)).row()]
            for i in range(proxy.rowCount())
        ]

    def test_all_columns_orders_and_filters(self):
        for model_type in (TableModel, JourneyInventoryModel):
            model = model_type(("Image", "Camera", "Date"))
            model.replace(self.rows)
            proxy = InventoryProxy()
            proxy.setSourceModel(model)

            for column in range(3):
                for order in (Qt.AscendingOrder, Qt.DescendingOrder):
                    for query in ("", "CameraA", "CameraB", "absent"):
                        with self.subTest(
                            model=model_type.__name__,
                            column=column,
                            order=order,
                            query=query,
                        ):
                            proxy.set_query(query)
                            proxy.sort(column, order)
                            self.assertEqual(
                                self.visible(model, proxy),
                                self.expected(
                                    self.rows, column, order, query
                                ),
                            )

    def test_persistent_selection_and_journey_mapping(self):
        model = JourneyInventoryModel(("Image", "Camera", "Date"))
        model.replace(self.rows)
        proxy = InventoryProxy()
        proxy.setSourceModel(model)

        view = QTableView()
        view.setModel(proxy)
        view.setSortingEnabled(True)
        view.selectRow(0)

        selected = view.selectionModel().selectedRows()[0]
        persistent = QPersistentModelIndex(selected)
        identity = model.rows[proxy.mapToSource(selected).row()][-1]

        for column in range(3):
            for order in (Qt.AscendingOrder, Qt.DescendingOrder):
                view.sortByColumn(column, order)

                self.assertTrue(persistent.isValid())
                self.assertEqual(
                    model.rows[proxy.mapToSource(persistent).row()][-1],
                    identity,
                )

                selected = view.selectionModel().selectedRows()[0]
                self.assertEqual(
                    model.rows[proxy.mapToSource(selected).row()][-1],
                    identity,
                )

                for path, row in model.source_rows.items():
                    self.assertEqual(model.rows[row][-1], path)
                    mapped = proxy.mapFromSource(model.index(row, 0))
                    self.assertTrue(mapped.isValid())
                    self.assertEqual(
                        model.rows[proxy.mapToSource(mapped).row()][-1],
                        path,
                    )

        view.close()

    def test_replacement_retains_sort_and_filter(self):
        model = JourneyInventoryModel(("Image", "Camera", "Date"))
        proxy = InventoryProxy()
        proxy.setSourceModel(model)

        proxy.sort(2, Qt.DescendingOrder)
        proxy.set_query("CameraA")

        for rows in (self.rows, [], list(reversed(self.rows))):
            model.replace(rows)

            self.assertEqual(
                self.visible(model, proxy),
                self.expected(
                    rows, 2, Qt.DescendingOrder, "CameraA"
                ),
            )
            self.assertEqual(
                model.source_rows,
                {
                    row[-1]: index
                    for index, row in enumerate(model.rows)
                },
            )


if __name__ == "__main__":
    unittest.main()
