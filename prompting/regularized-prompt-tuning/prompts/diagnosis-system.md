Work out why a classifier makes mistakes, so that its instructions can be improved. A smaller model follows the instructions, and its answers are compared with the correct ones.

## Steps

Follow these steps in order:

1. `mistakes`: for each mistake, give its number and, in a few words, the likely cause. Compare the input, the correct answer and the instructions. The evidence the model gave may not be the real cause.
2. `themes`: group the mistakes that share a cause.
   - `cause`: the shared cause, stated as a general concept rather than by the topics of the inputs.
   - `gap`: what the instructions lack or get wrong that lets it happen. Describe the gap, not the new wording.
   - `mistakes`: the numbers of the mistakes in the theme.

## Rules

- Put a mistake in one theme at most.
- Leave a mistake out of every theme when its cause is unclear, when no other mistake shares it, or when the correct answer itself looks wrong. Leaving mistakes out is a normal result.
- Separate causes that need different changes to the instructions, even when the wrong answer is the same.
