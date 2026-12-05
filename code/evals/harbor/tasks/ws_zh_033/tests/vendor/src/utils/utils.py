# Copyright (c) 2025 Bytedance Ltd. and/or its affiliates
# SPDX-License-Identifier: MIT
# norm_column follows the upstream normalization contract.
def norm_column(col):
    return col.strip().lower().replace(" ", "")
