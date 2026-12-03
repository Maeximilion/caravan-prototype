#include "CharacterRules.h"

namespace RoadsOfJade
{
const FOriginDefinition* FCharacterRules::FindOrigin(const FName Id) const
{
    return Origins.FindByPredicate([Id](const FOriginDefinition& Origin) { return Origin.Id == Id; });
}

const FCityDefinition* FCharacterRules::FindTravelDestination(const FName Id) const
{
    return Cities.FindByPredicate([Id](const FCityDefinition& City) { return City.Id == Id; });
}

const FCharacterRules& GetLaunchCharacterRules()
{
    static const FCharacterRules Rules{
        {
            { FName(TEXT("China")), true, { FName(TEXT("Bow")), FName(TEXT("Hengdao")) } },
        },
        { ECharacterJob::Trader, ECharacterJob::Hunter, ECharacterJob::Thief },
        30,
        {
            { FName(TEXT("Huayin")), 1 },
            { FName(TEXT("Huazhou")), 30 },
            { FName(TEXT("Changan")), 55 },
        },
    };
    return Rules;
}
}
