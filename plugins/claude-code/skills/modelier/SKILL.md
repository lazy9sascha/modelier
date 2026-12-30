---
name: modelier
description: Select the agent, model and effort for a worker from the user's policy and the quota that is left. Use before each `orca orchestration worker-start`, when you select a reviewer, or when the user asks which model must do a task.
---

# Modelier

Select the model with `modelier`. Do not select it from memory, because the quota changes.

1. Read `policy` in `~/.config/modelier/config.json`, or in `$XDG_CONFIG_HOME/modelier/config.json` if this variable is set. A relative path starts at the folder of that file. If the file does not exist, ask the user for the policy file.
2. Select the type of the task.
   - Tier: `trivial`, `fast`, `standard` or `frontier`.
   - Domain: `coding`, `agentic`, `reasoning`, `planning`, `review`, `writing`, `knowledge`, `korean`, `visual`, `classification` or `general`.
3. Run the command before each worker start. Do not use an earlier answer again.

   ```sh
   modelier route --policy <file> --tier standard --domain coding
   ```

   For a review, add `--author <route>` for each route that wrote the work. The reviewer then has a different vendor.
4. Start the worker with the agent, model and effort of `primary`. Put the task type before the command:

   ```sh
   MODELIER_TASK=standard/coding orca orchestration worker-start --agent <agent> --model <model> --effort <effort> ...
   ```

   - If `primary` has no effort, omit `--effort`.
   - For a review, also add the author: `MODELIER_TASK=frontier/review MODELIER_AUTHOR=<route>`. Write two or more authors in one value with a comma: `MODELIER_AUTHOR=<route>,<route>`.
   - Write the agent, model and effort as text and not as a shell variable. The hook cannot read a variable.

A hook then checks the start. If it gives a warning, tell the user, or correct the start. If it refuses the start, run `modelier route` again and use its answer. Do not go around the hook.

- Exit 3 means that no route is available. Stop and tell the user.
- Never add `--allow-overflow` unless the user asks for paid extra usage in this request. The hook does not permit paid extra usage. In the mode `block` it refuses this start. Then stop and tell the user.
